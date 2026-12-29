# -*- coding: utf-8 -*-
"""Biblioteca de historias do PapelVivo (descoberta, edicao, ajuste e upload).

ARQUITETURA ABERTA: nenhuma historia e fixa no codigo. Toda subpasta em
dados/biblioteca/ com imagens cena-NN.* vira uma historia pronta para
animar. Suporta historia.json (titulo, referencia, ordem, estilo, receita,
arquivada), cenas.json e fallback LISTA*.md.
"""
import glob
import io
import json
import os
import re
import shutil
import threading
import unicodedata
import zipfile

EXTS = (".jpg", ".jpeg", ".png", ".webp")
_RE_CENA = re.compile(r"^cena-(\d+)", re.IGNORECASE)

MODIFICADORES_AJUSTE = {
    "mais_devagar": "much slower, more deliberate stepped poses",
    "mais_sutil": "very subtle gentle movement, minimal body displacement",
    "mais_expressivo": "clearer expressive gesture and fuller stepped poses",
    "fundo_travado": "background completely frozen and still, locked static camera",
}

_CACHE_LOCK = threading.Lock()
_CACHE = {}  # biblioteca_dir -> (assinatura, lista)


def _ler_json(caminho):
    try:
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _gravar_json(caminho, dados):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, caminho)


def _titulo_do_arquivo(nome):
    base = os.path.splitext(nome)[0]
    base = _RE_CENA.sub("", base).strip("-_ ")
    return base.replace("-", " ").replace("_", " ").strip().capitalize()


def _slugificar(texto):
    norm = unicodedata.normalize("NFKD", str(texto or ""))
    ascii_txt = norm.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_txt).strip("-")
    return slug or "historia"


def invalidar_cache(biblioteca_dir=None):
    with _CACHE_LOCK:
        if biblioteca_dir:
            _CACHE.pop(os.path.abspath(biblioteca_dir), None)
        else:
            _CACHE.clear()


def _assinatura_dir(biblioteca_dir):
    if not os.path.isdir(biblioteca_dir):
        return ()
    itens = []
    try:
        for nome in sorted(os.listdir(biblioteca_dir)):
            p = os.path.join(biblioteca_dir, nome)
            if os.path.isdir(p):
                st = os.stat(p)
                sub = []
                for arq in ("historia.json", "cenas.json"):
                    ap = os.path.join(p, arq)
                    if os.path.exists(ap):
                        sub.append((arq, os.stat(ap).st_mtime_ns))
                itens.append((nome, st.st_mtime_ns, tuple(sub)))
    except OSError:
        return None
    return tuple(itens)


def _parse_lista_md(pasta):
    """Extrai {numero: (titulo, movimento)} de LISTA*.md ou comandos.md."""
    achados = {}
    caminhos = sorted(
        glob.glob(os.path.join(pasta, "LISTA*.md"))
        + glob.glob(os.path.join(pasta, "LISTA*.MD"))
        + glob.glob(os.path.join(pasta, "comandos*.md"))
        + glob.glob(os.path.join(pasta, "COMANDOS*.MD"))
    )
    for caminho in caminhos:
        try:
            with open(caminho, encoding="utf-8", errors="replace") as f:
                texto = f.read()
        except Exception:
            continue
        for linha in texto.splitlines():
            linha = linha.strip()
            m = re.match(r"^(\d{1,2})\.\s+\*\*cena-\d+[^*]*\*\*\s*[—-]\s*(.+)$", linha)
            if m:
                num = m.group(1).zfill(2)
                tag = re.search(r"\*\*(cena-\d+[^*]*)\*\*", linha)
                titulo = _titulo_do_arquivo(tag.group(1)) if tag else ("Cena " + num)
                achados.setdefault(num, (titulo, m.group(2).strip()))
                continue
            if linha.startswith("|") and "---" not in linha:
                celulas = [c.strip() for c in linha.strip("|").split("|")]
                if not celulas or not re.fullmatch(r"\d{1,2}", celulas[0] or ""):
                    continue
                num = celulas[0].zfill(2)
                if len(celulas) >= 4:
                    titulo, movimento = celulas[2], celulas[3]
                elif len(celulas) == 3:
                    titulo, movimento = celulas[2], celulas[2]
                else:
                    continue
                titulo = re.sub(r"\s+", " ", titulo).strip()
                if len(titulo) > 64:
                    titulo = titulo[:61].rsplit(" ", 1)[0] + "..."
                achados.setdefault(num, (titulo, movimento.strip()))
    return achados


def descobrir(biblioteca_dir, incluir_arquivadas=True):
    """Retorna a lista de historias com suas cenas, com cache por mtime."""
    chave = os.path.abspath(biblioteca_dir)
    sig = _assinatura_dir(biblioteca_dir)
    with _CACHE_LOCK:
        cached = _CACHE.get(chave)
        if cached and sig is not None and cached[0] == sig:
            historias = cached[1]
            if incluir_arquivadas:
                return historias
            return [h for h in historias if not h.get("arquivada")]

    historias = []
    if not os.path.isdir(biblioteca_dir):
        return historias
    for nome in sorted(os.listdir(biblioteca_dir)):
        pasta = os.path.join(biblioteca_dir, nome)
        if not os.path.isdir(pasta):
            continue
        arquivos = {}
        for arq in sorted(os.listdir(pasta)):
            if os.path.splitext(arq)[1].lower() not in EXTS:
                continue
            # cena-<num>-fim.jpg e o QUADRO FINAL (motor Wan Fun InP),
            # nunca a imagem da cena; sem esta guarda ele ordena antes
            # de cena-<num>.jpg e tomaria o lugar da imagem inicial.
            if re.search(r"-fim$", os.path.splitext(arq)[0], re.IGNORECASE):
                continue
            m = _RE_CENA.match(arq)
            if m:
                arquivos.setdefault(m.group(1).zfill(2), arq)
        if not arquivos:
            continue
        meta = _ler_json(os.path.join(pasta, "historia.json")) or {}
        cenas_meta = _ler_json(os.path.join(pasta, "cenas.json")) or {}
        da_lista = _parse_lista_md(pasta)
        cenas = []
        for num in sorted(arquivos):
            cm = cenas_meta.get(num) or {}
            titulo = cm.get("titulo")
            movimento = cm.get("movimento")
            if not titulo or not movimento:
                lt, lm = da_lista.get(num, (None, None))
                titulo = titulo or lt or _titulo_do_arquivo(arquivos[num]) or ("Cena " + num)
                movimento = movimento or lm or ""
            cenas.append({
                "numero": num,
                "arquivo": arquivos[num],
                "titulo": titulo,
                "movimento": movimento,
                "prompt": cm.get("prompt") or movimento,
                "ultimo_ajuste": cm.get("ultimo_ajuste") or "",
                "seed": cm.get("seed"),
            })
        historias.append({
            "id": nome,
            "titulo": meta.get("titulo") or nome.replace("-", " ").replace("_", " ").title(),
            "referencia": meta.get("referencia") or "",
            "ordem": meta.get("ordem", 99),
            "estilo": meta.get("estilo") or "papercraft-stopmotion",
            "receita": meta.get("receita") or "rapida",
            "arquivada": bool(meta.get("arquivada", False)),
            "pasta": pasta,
            "cenas": cenas,
        })
    historias.sort(key=lambda h: (h["ordem"], h["titulo"]))
    with _CACHE_LOCK:
        if sig is not None:
            _CACHE[chave] = (sig, historias)
    if incluir_arquivadas:
        return historias
    return [h for h in historias if not h.get("arquivada")]


def achar(historia_id, historias=None, biblioteca_dir=None):
    if historias is None:
        historias = descobrir(biblioteca_dir, incluir_arquivadas=True)
    for h in historias:
        if h["id"] == historia_id:
            return h
    return None


def salvar_historia_meta(biblioteca_dir, historia_id, **campos):
    h = achar(historia_id, biblioteca_dir=biblioteca_dir)
    if not h:
        return False
    caminho = os.path.join(h["pasta"], "historia.json")
    meta = _ler_json(caminho) or {
        "titulo": h["titulo"],
        "referencia": h["referencia"],
        "ordem": h["ordem"],
    }
    for k, v in campos.items():
        if v is not None:
            meta[k] = v
    _gravar_json(caminho, meta)
    invalidar_cache(biblioteca_dir)
    return True


def salvar_comando(biblioteca_dir, historia_id, numero, movimento, prompt,
                   ultimo_ajuste=None, seed=None):
    """Grava comando (roteiro + motor) de uma cena no cenas.json."""
    h = achar(historia_id, biblioteca_dir=biblioteca_dir)
    if not h:
        return False
    if not any(c["numero"] == numero for c in h["cenas"]):
        return False
    caminho = os.path.join(h["pasta"], "cenas.json")
    dados = _ler_json(caminho) or {}
    entrada = dict(dados.get(numero) or {})
    if movimento is not None:
        entrada["movimento"] = str(movimento).strip()
    if prompt is not None:
        entrada["prompt"] = str(prompt).strip()
    if ultimo_ajuste is not None:
        entrada["ultimo_ajuste"] = str(ultimo_ajuste).strip()
    if seed is not None:
        entrada["seed"] = int(seed)
    dados[numero] = entrada
    _gravar_json(caminho, dados)
    invalidar_cache(biblioteca_dir)
    return True


def montar_prompt_ajustado(prompt_atual, ajuste_usuario, modificadores=None):
    """Incorpora ajuste do usuario sem inventar conteudo novo de roteiro."""
    base = (prompt_atual or "").strip().rstrip(".,;")
    extras = []
    for mod in (modificadores or []):
        txt = MODIFICADORES_AJUSTE.get(mod)
        if txt:
            extras.append(txt)
    ajuste = (ajuste_usuario or "").strip()
    if ajuste:
        extras.append("adjustment: " + ajuste)
    if not extras:
        return base
    return (base + "; " + "; ".join(extras)) if base else "; ".join(extras)


def remover_historia(biblioteca_dir, historia_id, thumbs_dir=None):
    """Remove a pasta da historia da biblioteca (nao apaga videos prontos)."""
    h = achar(historia_id, biblioteca_dir=biblioteca_dir)
    if not h:
        return False, "Historia nao encontrada na biblioteca."
    pasta = os.path.abspath(h["pasta"])
    raiz = os.path.abspath(biblioteca_dir)
    if os.path.dirname(pasta) != raiz:
        return False, "Caminho de historia invalido."
    try:
        shutil.rmtree(pasta)
    except OSError as e:
        return False, "Nao consegui remover a pasta da historia: %s" % e
    if thumbs_dir:
        tp = os.path.join(os.path.abspath(thumbs_dir), historia_id)
        if os.path.isdir(tp) and os.path.dirname(tp) == os.path.abspath(thumbs_dir):
            shutil.rmtree(tp, ignore_errors=True)
    invalidar_cache(biblioteca_dir)
    return True, "Historia removida da biblioteca."


def _slug_disponivel(biblioteca_dir, base_slug):
    slug = _slugificar(base_slug)
    cand = slug
    i = 2
    while os.path.exists(os.path.join(biblioteca_dir, cand)):
        cand = "%s-%d" % (slug, i)
        i += 1
    return cand


def importar_pasta(biblioteca_dir, pasta_origem, titulo=None, referencia=None,
                   estilo=None, receita=None):
    """Importa uma pasta local pronta (cenas + comandos) para a biblioteca."""
    if not pasta_origem or not os.path.isdir(pasta_origem):
        raise ValueError("Pasta de origem nao encontrada.")
    imagens = []
    extras = []
    for arq in sorted(os.listdir(pasta_origem)):
        full = os.path.join(pasta_origem, arq)
        if not os.path.isfile(full):
            continue
        ext = os.path.splitext(arq)[1].lower()
        if ext in EXTS and _RE_CENA.match(arq):
            imagens.append(arq)
        elif arq.lower() in ("cenas.json", "historia.json") or (
            arq.lower().endswith(".md")
            and (arq.upper().startswith("LISTA") or arq.upper().startswith("COMANDOS"))
        ):
            extras.append(arq)
    if not imagens:
        raise ValueError(
            "Nenhuma cena numerada encontrada (esperado cena-01.jpg, cena-02.jpg...)."
        )

    meta_orig = _ler_json(os.path.join(pasta_origem, "historia.json")) or {}
    titulo_final = (titulo or meta_orig.get("titulo")
                    or os.path.basename(os.path.abspath(pasta_origem))
                    .replace("-", " ").replace("_", " ").title())
    slug = _slug_disponivel(biblioteca_dir, os.path.basename(os.path.abspath(pasta_origem)) or titulo_final)
    destino = os.path.join(biblioteca_dir, slug)
    os.makedirs(destino, exist_ok=True)
    for arq in imagens + extras:
        shutil.copy2(os.path.join(pasta_origem, arq), os.path.join(destino, arq))

    historias = descobrir(biblioteca_dir, incluir_arquivadas=True)
    max_ordem = max([h.get("ordem", 0) for h in historias] + [0])
    meta_nova = dict(meta_orig)
    meta_nova["titulo"] = titulo_final
    if referencia is not None:
        meta_nova["referencia"] = referencia
    else:
        meta_nova.setdefault("referencia", "")
    meta_nova["ordem"] = meta_orig.get("ordem", max_ordem + 1)
    meta_nova["estilo"] = estilo or meta_orig.get("estilo") or "papercraft-stopmotion"
    meta_nova["receita"] = receita or meta_orig.get("receita") or "rapida"
    meta_nova["arquivada"] = False
    _gravar_json(os.path.join(destino, "historia.json"), meta_nova)
    invalidar_cache(biblioteca_dir)
    return achar(slug, biblioteca_dir=biblioteca_dir)


def importar_zip(biblioteca_dir, zip_bytes, nome_arquivo="nova-historia.zip",
                 titulo=None, referencia=None, estilo=None, receita=None):
    """Importa um arquivo .zip contendo cenas numeradas e arquivo de comandos."""
    if not zip_bytes:
        raise ValueError("Arquivo ZIP vazio.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise ValueError("O arquivo enviado nao e um ZIP valido.")

    with zf:
        membros = [m for m in zf.infolist()
                   if not m.is_dir() and "__MACOSX" not in m.filename]
        # Identifica prefixo comum caso o zip tenha 1 pasta raiz
        caminhos = [m.filename.replace("\\", "/").strip("/") for m in membros]
        prefixo = ""
        tops = {c.split("/")[0] for c in caminhos if "/" in c}
        sem_pasta = [c for c in caminhos if "/" not in c]
        if len(tops) == 1 and not sem_pasta:
            prefixo = next(iter(tops)) + "/"

        arquivos_validos = []
        for m in membros:
            rel = m.filename.replace("\\", "/").strip("/")
            if prefixo and rel.startswith(prefixo):
                rel = rel[len(prefixo):]
            if not rel or "/" in rel or ".." in rel:
                continue
            ext = os.path.splitext(rel)[1].lower()
            if (ext in EXTS and _RE_CENA.match(rel)) or rel.lower() in (
                "cenas.json", "historia.json"
            ) or (rel.lower().endswith(".md") and (
                rel.upper().startswith("LISTA") or rel.upper().startswith("COMANDOS")
            )):
                arquivos_validos.append((m, rel))

        tem_cenas = any(
            os.path.splitext(rel)[1].lower() in EXTS and _RE_CENA.match(rel)
            for _, rel in arquivos_validos
        )
        if not tem_cenas:
            raise ValueError(
                "O ZIP nao contem cenas numeradas (cena-01.jpg, cena-02.jpg...)."
            )

        base_nome = os.path.splitext(os.path.basename(nome_arquivo or "historia"))[0]
        if prefixo:
            base_nome = prefixo.rstrip("/")
        slug = _slug_disponivel(biblioteca_dir, base_nome)
        destino = os.path.join(biblioteca_dir, slug)
        os.makedirs(destino, exist_ok=True)
        for m, rel in arquivos_validos:
            with zf.open(m) as src, open(os.path.join(destino, rel), "wb") as dst:
                shutil.copyfileobj(src, dst)

    meta_orig = _ler_json(os.path.join(destino, "historia.json")) or {}
    historias = descobrir(biblioteca_dir, incluir_arquivadas=True)
    max_ordem = max([h.get("ordem", 0) for h in historias] + [0])
    meta_nova = dict(meta_orig)
    meta_nova["titulo"] = (
        titulo or meta_orig.get("titulo")
        or base_nome.replace("-", " ").replace("_", " ").title()
    )
    meta_nova["referencia"] = (
        referencia if referencia is not None else meta_orig.get("referencia", "")
    )
    meta_nova["ordem"] = meta_orig.get("ordem", max_ordem + 1)
    meta_nova["estilo"] = estilo or meta_orig.get("estilo") or "papercraft-stopmotion"
    meta_nova["receita"] = receita or meta_orig.get("receita") or "rapida"
    meta_nova["arquivada"] = False
    _gravar_json(os.path.join(destino, "historia.json"), meta_nova)
    invalidar_cache(biblioteca_dir)
    return achar(slug, biblioteca_dir=biblioteca_dir)
