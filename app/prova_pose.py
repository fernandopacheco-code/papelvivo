# -*- coding: utf-8 -*-
"""Prova de uma pose. O caminho do projeto entra por argumento.

Nao grava nome de historia. A cena 1, a primeira sequencia humanoide
e a primeira pose que gera saem do roteiro. Uma pose so.
"""
import json
import math
import os
import sys
import tempfile
import time

import numpy as np
from PIL import Image, ImageFilter

from app import colagem, esqueleto, matting
from app import workflow_pose as wf
from app.comfy import Cliente, ErroComfy
from app.config import carregar
from app.motor import Motor
from app.roteiro import conferir

DILATACAO = 16
_MARCA = os.path.join(tempfile.gettempdir(), "papelvivo-prova-comfy.txt")
_NOS = (
    "SDPoseKeypointExtractor", "PreviewAny", "IPAdapterAdvanced",
    "IPAdapterModelLoader", "CLIPVisionLoader", "ControlNetLoader",
    "ControlNetApplyAdvanced", "DifferentialDiffusion", "GrowMask",
    "FeatherMask", "ImageToMask", "SetLatentNoiseMask", "KSampler",
    "VAEEncode", "CheckpointLoaderSimple", "SaveImage", "LoadImage",
)


def _ordem_seq(numero):
    texto = str(numero or "")
    if "." in texto:
        return int(texto.split(".", 1)[1])
    return int(texto)


def _juntar(pasta, relativo):
    partes = [p for p in (relativo or "").replace("\\", "/").split("/") if p not in ("", ".")]
    return os.path.join(pasta, *partes)


def mestre_relativo(plano, nome):
    for pessoa in plano.get("personagens") or []:
        if pessoa.get("nome") == nome:
            return pessoa.get("mestre") or ""
    return ""


def primeira_pose(plano):
    """Cena 1, primeira sequencia humanoide, primeira pose que gera."""
    cena = None
    for item in plano.get("cenas") or []:
        if int(item.get("numero") or 0) == 1:
            cena = item
            break
    if cena is None:
        raise RuntimeError("cena 1 ausente")
    seq = None
    for item in cena.get("sequencias") or []:
        if (item.get("corpo") or "") == "humanoide":
            seq = item
            break
    if seq is None:
        raise RuntimeError("cena 1 sem sequencia humanoide")
    pose = None
    anterior = None
    for item in seq.get("poses") or []:
        if item.get("gera") and (item.get("deslocamento") or "") != "igual":
            pose = item
            break
        anterior = item
    if pose is None:
        raise RuntimeError("sequencia sem pose de movimento")
    ordem = _ordem_seq(seq.get("numero"))
    pid = "c%02d-s%02d-p%03d" % (int(cena["numero"]), ordem, int(pose["indice"]))
    return {
        "cena": cena,
        "sequencia": seq,
        "ordem": ordem,
        "pose": pose,
        "anterior": anterior,
        "id": pid,
    }


def caminho_anterior(pasta, cena, seq, anterior):
    base = _juntar(pasta, cena.get("base"))
    if anterior is None or not anterior.get("gera"):
        return base
    ordem = _ordem_seq(seq.get("numero"))
    pid = "c%02d-s%02d-p%03d" % (int(cena["numero"]), ordem, int(anterior["indice"]))
    caminho = os.path.join(pasta, "poses", pid + ".png")
    if not os.path.isfile(caminho):
        raise SystemExit("pose anterior ausente: %s" % caminho)
    return caminho


def _salvar(im, caminho):
    pasta = os.path.dirname(caminho)
    if pasta:
        os.makedirs(pasta, exist_ok=True)
    tmp = caminho + ".tmp.png"
    im.save(tmp, "PNG")
    os.replace(tmp, caminho)


def _rgb(caminho):
    with Image.open(caminho) as im:
        return im.convert("RGB")


def _quadrada(im):
    im = im.convert("RGB")
    w, h = im.size
    lado = max(w, h)
    if w == h:
        return im
    src = np.array(im)
    tela = np.zeros((lado, lado, 3), dtype=np.uint8)
    x = (lado - w) // 2
    y = (lado - h) // 2
    tela[y:y + h, x:x + w] = src
    if y > 0:
        tela[:y, x:x + w] = src[0:1]
        tela[y + h:, x:x + w] = src[-1:]
    if x > 0:
        tela[:, :x] = tela[:, x:x + 1]
        tela[:, x + w:] = tela[:, x + w - 1:x + w]
    return Image.fromarray(tela, "RGB")


def _mascara_rgb(binaria):
    g = (np.asarray(binaria).astype(np.uint8) * 255)
    return Image.fromarray(np.stack([g, g, g], axis=-1), "RGB")


def _snap_caixa(x0, y0, x1, y1, largura, altura, margem=48):
    x0 = max(0, int(x0) - margem)
    y0 = max(0, int(y0) - margem)
    x1 = min(int(largura), int(math.ceil(x1)) + margem)
    y1 = min(int(altura), int(math.ceil(y1)) + margem)
    x0 = (max(0, x0) // 8) * 8
    y0 = (max(0, y0) // 8) * 8
    w = x1 - x0
    h = y1 - y0
    w = min(int(largura) - x0, int(math.ceil(w / 8.0) * 8))
    h = min(int(altura) - y0, int(math.ceil(h / 8.0) * 8))
    w = (w // 8) * 8
    h = (h // 8) * 8
    if x0 + w > largura:
        w = ((largura - x0) // 8) * 8
    if y0 + h > altura:
        h = ((altura - y0) // 8) * 8
    if w < 64 or h < 64:
        return None
    return int(x0), int(y0), int(w), int(h)


def _sobrepoe(a, b, margem):
    return not (a[2] + margem < b[0] or b[2] + margem < a[0] or a[3] + margem < b[1] or b[3] + margem < a[1])


def _fundir(comps, margem=32):
    itens = [[c[0], c[1], c[2], c[3]] for c in comps]
    mudou = True
    while mudou:
        mudou = False
        i = 0
        while i < len(itens):
            j = i + 1
            while j < len(itens):
                if _sobrepoe(itens[i], itens[j], margem):
                    a, b = itens[i], itens[j]
                    itens[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del itens[j]
                    mudou = True
                else:
                    j += 1
            i += 1
    return itens


def _faixas(binaria, largura, altura):
    alvos = []
    y = 0
    passo = 640
    while y < altura:
        y1 = min(altura, y + passo)
        if np.any(binaria[y:y1]):
            caixa = _snap_caixa(0, max(0, y - 32), largura, min(altura, y1 + 32), largura, altura, margem=0)
            if caixa:
                alvos.append(caixa)
        y = y1
    return alvos


def _janelas(x0, y0, x1, y1, lado=420, passo=300):
    """Pedaços do retângulo. Um buraco com forma de pessoa vira outra pessoa."""
    largura = max(1, x1 - x0)
    altura = max(1, y1 - y0)
    if largura <= lado and altura <= lado:
        yield int(x0), int(y0), int(x1), int(y1)
        return
    y = int(y0)
    while y < y1:
        yb = min(int(y1), y + lado)
        x = int(x0)
        while x < x1:
            xb = min(int(x1), x + lado)
            yield x, y, xb, yb
            if xb >= x1:
                break
            x += passo
        if yb >= y1:
            break
        y += passo


def alvos_do_prato(binaria):
    """Um recorte por pedaço de figura, com margem de cenário. Não funde a cena inteira."""
    altura, largura = binaria.shape
    comps = matting.componentes(binaria, passo=4, area_minima=800)
    vistos = []
    alvos = []
    for x0, y0, x1, y1, _area in comps:
        for xa, ya, xb, yb in _janelas(x0, y0, x1, y1):
            if not np.any(binaria[ya:yb, xa:xb]):
                continue
            snap = _snap_caixa(xa, ya, xb, yb, largura, altura, margem=112)
            if not snap or snap in vistos:
                continue
            vistos.append(snap)
            alvos.append(snap)
    if alvos:
        return alvos
    return _faixas(binaria, largura, altura)


def preparar_mascara(base_im):
    binaria, limiar, fracao, vistos = matting.personagens(base_im)
    print("MASCARA rodadas %s" % (" ".join("%.3f" % g for g in vistos),), flush=True)
    return None, binaria, limiar, fracao


def _sobrepor(im, binaria, caminho):
    base = np.array(im.convert("RGB"))
    sel = np.asarray(binaria).astype(bool)
    if sel.shape != base.shape[:2]:
        raise RuntimeError("mascara e base com tamanhos diferentes")
    mist = base.copy()
    mist[sel, 0] = np.clip(base[sel, 0].astype(np.int16) // 2 + 120, 0, 255)
    vis = Image.fromarray(mist, "RGB")
    vis.thumbnail((540, 960), Image.Resampling.LANCZOS)
    _salvar(vis, caminho)


def pessoa_principal(texto):
    frames = json.loads(texto) if isinstance(texto, str) else texto
    if isinstance(frames, dict):
        frames = [frames]
    melhor = None
    nota = -1.0
    for frame in frames or []:
        for pessoa in frame.get("people") or []:
            n = esqueleto.confianca_corpo(pessoa)
            if n > nota:
                nota = n
                melhor = pessoa
    return melhor, float(nota)


def tem_cpu_vae(stats):
    if not stats:
        return False
    argv = (stats.get("system") or {}).get("argv")
    if isinstance(argv, str):
        return "--cpu-vae" in argv.split()
    if isinstance(argv, (list, tuple)):
        return "--cpu-vae" in list(argv)
    return False


def _prog(info):
    passo = info.get("passo")
    if not hasattr(_prog, "ultimo"):
        _prog.ultimo = None
    chave = (info.get("etapa"), passo)
    if chave == _prog.ultimo:
        return
    _prog.ultimo = chave
    print("  %s %s/%s" % (info.get("etapa"), passo, info.get("total_passos")), flush=True)


def liberar(cliente):
    try:
        cliente._req(
            "/free",
            json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
            "application/json",
            timeout=180,
        )
    except Exception as e:
        print("AVISO free: %s" % e, flush=True)
    time.sleep(2)


def exigir_cpu_vae(motor):
    stats = motor.consultar_stats(timeout=20)
    if not tem_cpu_vae(stats):
        raise SystemExit("system_stats sem --cpu-vae; a pose nao comeca")
    return stats


def exigir_nos(cliente):
    faltam = []
    for nome in _NOS:
        try:
            bruto = cliente._req("/object_info/" + nome, timeout=60)
        except Exception:
            faltam.append(nome)
            continue
        if isinstance(bruto, bytes):
            try:
                info = json.loads(bruto.decode("utf-8"))
            except Exception:
                info = {}
        else:
            info = bruto or {}
        if not isinstance(info, dict) or nome not in info:
            faltam.append(nome)
    if faltam:
        raise SystemExit("nos ausentes no motor: " + ", ".join(faltam))


def _texto_history(item):
    for saida in (item.get("outputs") or {}).values():
        texto = (saida or {}).get("text")
        if texto is None:
            continue
        if isinstance(texto, (list, tuple)):
            texto = texto[0] if texto else ""
        if texto:
            return texto
    raise RuntimeError("o passe A nao devolveu keypoints")


def _primeira_png(item):
    for saida in (item.get("outputs") or {}).values():
        for arq in (saida or {}).get("images") or []:
            nome = arq.get("filename") or ""
            if nome.lower().endswith(".png"):
                return nome, arq.get("subfolder") or "", arq.get("type") or "output"
    raise ErroComfy("o motor terminou sem PNG", json.dumps(item.get("outputs", {}))[:600])


def _baixar_png(cliente, item, destino):
    nome, sub, tipo = _primeira_png(item)
    cliente.baixar(nome, sub, tipo, destino)
    with Image.open(destino) as im:
        copia = im.convert("RGB")
        copia.load()
    return copia


def _oom(erro):
    texto = ((getattr(erro, "tecnico", "") or "") + " " + str(erro)).lower()
    return "out of memory" in texto or "outofmemory" in texto


def _falha_ip(erro):
    texto = ((getattr(erro, "tecnico", "") or "") + " " + str(erro)).lower()
    return "ipadapter" in texto or "ip-adapter" in texto or "clip vision" in texto or "clipvision" in texto


class _Troca:
    def __init__(self, pasta):
        self.pasta = pasta
        os.makedirs(pasta, exist_ok=True)
        self.n = 0

    def png(self, im, nome):
        self.n += 1
        caminho = os.path.join(self.pasta, "%02d-%s.png" % (self.n, nome))
        im.save(caminho, "PNG")
        return caminho


def _rodar(cliente, grafo):
    pid = cliente.enfileirar(grafo)
    t0 = time.time()
    item = cliente.acompanhar(pid, 2400, ao_progresso=_prog, inatividade_s=1200)
    return item, time.time() - t0, pid


def _upload(cliente, troca, im, nome):
    return cliente.enviar_imagem(troca.png(im, nome))


def _preencher_faixa(base_im, binaria, dilatacao=10, folga=14):
    """Estica o cenário dos lados para dentro da figura, e borra a emenda.

    O sampler com denoise 1 inteiro inventa outro quadro. A faixa já é o morro;
    o modelo só devolve a textura.
    """
    cru = np.asarray(binaria, dtype=bool)
    mask = matting._dilatar_bool(cru, dilatacao)
    base = np.array(base_im.convert("RGB"))
    h, w = mask.shape
    out = base.copy()
    for yy in range(h):
        row = mask[yy]
        if not row.any():
            continue
        livres = np.flatnonzero(~row)
        if livres.size == 0:
            continue
        buracos = np.flatnonzero(row)
        idx = np.searchsorted(livres, buracos)
        idx = np.clip(idx, 0, livres.size - 1)
        esq = np.clip(idx - 1, 0, livres.size - 1)
        dist_esq = np.abs(livres[esq].astype(np.int32) - buracos)
        dist_dir = np.abs(livres[idx].astype(np.int32) - buracos)
        usa_esq = dist_esq <= dist_dir
        perto = np.where(usa_esq, livres[esq], livres[idx]).astype(np.int32)
        src = np.clip(np.where(usa_esq, perto - folga, perto + folga), 0, w - 1)
        caiu = mask[yy, src]
        src = np.where(caiu, perto, src)
        out[yy, buracos] = base[yy, src]
    for raio in (6, 3):
        blur = np.array(Image.fromarray(out, "RGB").filter(ImageFilter.GaussianBlur(raio)))
        out[mask] = blur[mask]
    return Image.fromarray(out, "RGB"), mask


def produzir_prato(cliente, motor, base_im, binaria, destino, estilo, troca):
    if not np.any(binaria):
        raise SystemExit("matting nao achou personagem para apagar")
    preenchida, zona_fill = _preencher_faixa(base_im, binaria)
    positivo = ((estilo or "").strip().rstrip(",") + ", " if (estilo or "").strip() else "")
    positivo += "empty painted landscape, continuing the backdrop, no people, no animals"
    largura, altura = base_im.size
    meio = altura // 2
    cortes = (
        (0, 0, largura, min(altura, meio + 80)),
        (0, max(0, meio - 80), largura, altura - max(0, meio - 80)),
    )
    print("PRATO faixas=%d denoise=0.46" % len(cortes), flush=True)
    acum = np.array(base_im.convert("RGB"), dtype=np.uint8)
    zona_total = np.zeros(acum.shape[:2], dtype=bool)
    for i, (x, y, w, h) in enumerate(cortes):
        if not np.any(zona_fill[y:y + h, x:x + w]):
            continue
        exigir_cpu_vae(motor)
        tw, th = wf.tamanho_trabalho(w, h, 512, 768)
        pedaco = zona_fill[y:y + h, x:x + w]
        crop = preenchida.crop((x, y, x + w, y + h)).resize((tw, th), Image.Resampling.LANCZOS)
        mask = _mascara_rgb(pedaco).resize((tw, th), Image.Resampling.NEAREST)
        print("PRATO %d/%d caixa=%s trabalho=%dx%d" % (i + 1, len(cortes), (x, y, w, h), tw, th), flush=True)
        nome_c = _upload(cliente, troca, crop, "prato-crop")
        nome_m = _upload(cliente, troca, mask, "prato-mask")
        grafo = wf.grafo_prato(
            nome_c, nome_m, positivo, wf.NEGATIVO_PRATO,
            771001 + i, "pv-prato-%02d" % (i + 1),
            denoise=0.46, cfg=3.5,
        )
        item, segundos, pid = _rodar(cliente, grafo)
        print("PRATO %d prompt=%s tempo=%.1fs" % (i + 1, pid, segundos), flush=True)
        cheio = os.path.join(troca.pasta, "prato-saida-%02d.png" % (i + 1))
        saida = _baixar_png(cliente, item, cheio)
        saida = saida.resize((w, h), Image.Resampling.LANCZOS)
        colada, zona = colagem.compor(Image.fromarray(acum, "RGB"), saida, pedaco, x, y, dilatacao=DILATACAO)
        acum = np.array(colada, dtype=np.uint8)
        zona_total |= zona
    liberar(cliente)
    prato = Image.fromarray(acum, "RGB")
    _salvar(prato, destino)
    return prato, zona_total


def extrair_esqueleto(cliente, motor, caminho_png, troca, exigir=True):
    exigir_cpu_vae(motor)
    with Image.open(caminho_png) as im:
        quadro = im.convert("RGB")
    nome = _upload(cliente, troca, quadro, "passe-a")
    grafo = wf.grafo_passe_a(nome)
    print("PASSE_A", flush=True)
    item, segundos, pid = _rodar(cliente, grafo)
    print("PASSE_A fim %.1fs prompt=%s" % (segundos, pid), flush=True)
    texto = _texto_history(item)
    liberar(cliente)
    pessoa, nota = pessoa_principal(texto)
    if pessoa is None or nota < esqueleto.LIMIAR:
        print("esqueleto sem confiança (%.3f)" % nota, flush=True)
        if exigir:
            raise SystemExit("esqueleto sem confiança")
        return None, nota, pid, segundos
    print("PASSE_A_OK confianca=%.3f" % nota, flush=True)
    return pessoa, nota, pid, segundos


def _prompt_pose(estilo, deslocamento, negativo_roteiro):
    gloss = esqueleto.frase_sampler(deslocamento)
    base = (estilo or "").strip().rstrip(",")
    pedacos = [p for p in (base, gloss, "single illustrated character, same clothes") if p]
    negativo = (negativo_roteiro or "").strip() or wf.NEGATIVO_PADRAO
    return ", ".join(pedacos), negativo


def _alfa_da_pose(recorte, corpo):
    mt = matting.matte(recorte)
    zona = colagem.dilatar(corpo, 24)
    if not zona.any():
        return np.clip(mt, 0.0, 1.0)
    cobertura = float((mt * zona).sum())
    if cobertura < 0.05 * float(zona.sum()):
        print("MATTING fraco; uso a silhueta", flush=True)
        return zona.astype(np.float32)
    return np.clip(mt * zona.astype(np.float32), 0.0, 1.0)


def _montar_trabalho(anterior, pessoa_nova, silhueta, max_w, max_h):
    w_img, h_img = anterior.size
    bb_osseo = esqueleto.bbox_pontos(pessoa_nova)
    bb_sil = matting.bbox_mascara(silhueta) if silhueta is not None and np.any(silhueta) else None
    x, y, w, h = esqueleto.caixa(bb_sil, bb_osseo, w_img, h_img, folga=0.15)
    tw, th = wf.tamanho_trabalho(w, h, max_w, max_h)
    crop = anterior.crop((x, y, x + w, y + h)).resize((tw, th), Image.Resampling.LANCZOS)
    projetada = esqueleto.projetar(pessoa_nova, (x, y, w, h), tw, th)
    palito = esqueleto.desenhar(projetada, tw, th, espessura=4)
    if silhueta is not None and np.any(silhueta[y:y + h, x:x + w]):
        sil = Image.fromarray(silhueta[y:y + h, x:x + w].astype(np.uint8) * 255, "L")
        sil = np.array(sil.resize((tw, th), Image.Resampling.NEAREST)) > 127
    else:
        sil = np.zeros((th, tw), dtype=bool)
    ras = esqueleto.raster(projetada, tw, th, espessura=10, raio=18)
    if not sil.any():
        mascara = colagem.dilatar(ras, 24)
    else:
        mascara = sil | ras
    pessoa_caixa = esqueleto.projetar(pessoa_nova, (x, y, w, h), w, h)
    ras_caixa = esqueleto.raster(pessoa_caixa, w, h, espessura=18, raio=28)
    if silhueta is not None:
        corpo = silhueta[y:y + h, x:x + w] | ras_caixa
    else:
        corpo = ras_caixa
    return {
        "caixa": (x, y, w, h),
        "trabalho": (tw, th),
        "crop": crop,
        "palito": palito,
        "mascara": mascara,
        "corpo": corpo,
    }


def _tentar(cliente, motor, troca, anterior, prato_im, base_im, pacote,
            positivo, negativo, semente, denoise, pose_id, pasta):
    x, y, w, h = pacote["caixa"]
    tw, th = pacote["trabalho"]
    exigir_cpu_vae(motor)
    nome_c = _upload(cliente, troca, pacote["crop"], "recorte")
    nome_e = _upload(cliente, troca, pacote["palito"], "esqueleto")
    nome_m = _upload(cliente, troca, _mascara_rgb(pacote["mascara"]), "mascara")
    nome_i = _upload(cliente, troca, pacote["mestre"], "mestre")
    prefixo = "pv-%s-d%02d" % (pose_id, int(round(denoise * 100)))
    grafo = wf.grafo_passe_b(
        nome_c, nome_e, nome_m, nome_i, positivo, negativo, semente, denoise, prefixo,
    )
    print("DENOISE %.2f" % denoise, flush=True)
    try:
        item, segundos, pid = _rodar(cliente, grafo)
    except ErroComfy as e:
        if _falha_ip(e):
            print("FAILED IP-Adapter: %s" % (e.tecnico or e), flush=True)
            raise SystemExit("IP-Adapter nao carregou")
        raise
    print("DENOISE %.2f prompt=%s tempo=%.1fs" % (denoise, pid, segundos), flush=True)
    cheio = os.path.join(troca.pasta, "passe-b-%.2f.png" % denoise)
    saida = _baixar_png(cliente, item, cheio)
    liberar(cliente)
    saida = saida.resize((w, h), Image.Resampling.LANCZOS)
    alfa = _alfa_da_pose(saida, pacote["corpo"])
    colada, zona = colagem.compor(prato_im, saida, alfa, x, y, dilatacao=DILATACAO)
    tentativa = os.path.join(pasta, "tentativas", "%s-denoise%03d.png" % (pose_id, int(round(denoise * 100))))
    zona_path = os.path.join(pasta, "tentativas", "%s-denoise%03d-mascara.png" % (pose_id, int(round(denoise * 100))))
    _salvar(colada, tentativa)
    colagem.gravar_zona(zona, zona_path)
    prato_path = pacote["prato_path"]
    diff = colagem.teste_pixel(prato_path, tentativa, zona_path)
    print("PIXEL denoise=%.2f diff=%d" % (denoise, diff), flush=True)
    if diff != 0:
        raise SystemExit("teste de pixel falhou: %d" % diff)
    medida_im, _zona_b = colagem.compor(base_im, saida, alfa, x, y, dilatacao=DILATACAO)
    medida = os.path.join(troca.pasta, "medida-%.2f.png" % denoise)
    _salvar(medida_im, medida)
    pessoa_m, nota_m, _pid_m, _t = extrair_esqueleto(cliente, motor, medida, troca, exigir=False)
    if pessoa_m is None:
        delta = 0.0
    else:
        delta = esqueleto.delta_angulo(pacote["angulo_antes"], esqueleto.angulo_cabeca(pessoa_m))
    print("DENOISE %.2f delta=%+.2f confianca=%.3f" % (denoise, delta, nota_m), flush=True)
    return {
        "denoise": denoise,
        "tempo_pose_s": round(segundos, 2),
        "prompt_id": pid,
        "delta": delta,
        "confianca": nota_m,
        "teste_pixel": diff,
        "imagem": colada,
        "zona": zona,
        "palito": pacote["palito"],
    }


def _ligar(cfg):
    motor = Motor(cfg)
    ja = bool(motor.saudavel())
    ok, msg = motor.garantir(progresso=lambda s: print(s, flush=True))
    if not ok:
        raise SystemExit(msg)
    if (not ja) and motor.proc is not None:
        with open(_MARCA, "w", encoding="utf-8") as f:
            f.write("eu\n")
    stats = exigir_cpu_vae(motor)
    argv = (stats.get("system") or {}).get("argv")
    print("PRONTO cpu-vae %s" % (argv,), flush=True)
    cliente = Cliente(motor.url())
    exigir_nos(cliente)
    return motor, cliente


def _desligar(motor):
    if not os.path.isfile(_MARCA):
        print("MOTOR adotado; deixo ligado", flush=True)
        return
    print("MOTOR desligando", flush=True)
    motor.desligar()
    try:
        os.remove(_MARCA)
    except OSError:
        pass


def _ler_plano(pasta):
    with open(os.path.join(pasta, "roteiro.md"), encoding="utf-8") as f:
        texto = f.read()
    rel = conferir(texto, pasta=None)
    if not rel["ok"]:
        for erro in (rel.get("erros") or [])[:12]:
            print("ERRO roteiro L%s %s" % (erro.get("linha"), erro.get("mensagem")), flush=True)
        raise SystemExit("roteiro nao confere")
    return rel["plano"]


def _mask_path(pasta, cena):
    rel = (cena.get("prato") or "bases/prato.png").replace("\\", "/")
    raiz, _ext = os.path.splitext(rel)
    if raiz.endswith("-prato"):
        raiz = raiz[:-len("-prato")]
    return _juntar(pasta, raiz + "-mascara.png"), _juntar(pasta, raiz + "-mascara-previa.png")


def _binaria_de(caminho, tamanho):
    if not os.path.isfile(caminho):
        return None
    with Image.open(caminho) as im:
        if im.size != tamanho:
            return None
        return np.array(im.convert("L")) > 127


def _etapa_mascara(pasta, plano, esc):
    cena = esc["cena"]
    base_path = _juntar(pasta, cena.get("base"))
    base = _rgb(base_path)
    print("BASE %s" % (base.size,), flush=True)
    _bruto, binaria, limiar, fracao = preparar_mascara(base)
    comps = matting.componentes(binaria)
    print("MASCARA limiar=%.2f fracao=%.3f componentes=%d" % (limiar, fracao, len(comps)), flush=True)
    mask_path, previa = _mask_path(pasta, cena)
    _salvar(_mascara_rgb(binaria), mask_path)
    _sobrepor(base, binaria, previa)
    print("MASCARA_OK %s" % previa, flush=True)
    mestre = _juntar(pasta, mestre_relativo(plano, esc["sequencia"].get("personagem")))
    if os.path.isfile(mestre):
        with Image.open(mestre) as im:
            print("MESTRE %s" % (im.size,), flush=True)
    return mask_path, previa


def _sobre_palito(base_im, pessoa, caminho):
    desenho = esqueleto.desenhar(pessoa, base_im.size[0], base_im.size[1], espessura=6)
    base = np.array(base_im.convert("RGB"))
    palito = np.array(desenho)
    sel = palito.sum(axis=2) > 0
    base[sel] = palito[sel]
    vis = Image.fromarray(base, "RGB")
    vis.thumbnail((540, 960), Image.Resampling.LANCZOS)
    _salvar(vis, caminho)


def provar(pasta, etapa="tudo"):
    pasta = os.path.abspath(pasta)
    for sub in ("bases", "poses", "esqueletos", "tentativas"):
        os.makedirs(os.path.join(pasta, sub), exist_ok=True)
    plano = _ler_plano(pasta)
    esc = primeira_pose(plano)
    junta = esqueleto.junta_de(esc["pose"].get("deslocamento"))
    if junta not in esqueleto._OSSOS:
        raise SystemExit("a primeira pose de movimento nao gira uma junta: %s" % esc["pose"].get("deslocamento"))
    print("POSE %s %s" % (esc["id"], esc["pose"].get("deslocamento")), flush=True)
    if etapa == "mascara":
        _etapa_mascara(pasta, plano, esc)
        return {"id": esc["id"], "etapa": etapa}

    cfg = carregar()
    motor = None
    try:
        motor, cliente = _ligar(cfg)
        troca = _Troca(os.path.join(tempfile.gettempdir(), "papelvivo-prova-%s" % esc["id"]))
        cena = esc["cena"]
        estilo = (plano.get("cabecalho") or {}).get("prompt_estilo") or ""
        negativo_roteiro = (plano.get("cabecalho") or {}).get("negativo") or ""
        base_path = caminho_anterior(pasta, cena, esc["sequencia"], esc["anterior"])
        prato_path = _juntar(pasta, cena.get("prato"))
        base_im = _rgb(base_path)
        mask_path, previa = _mask_path(pasta, cena)
        binaria = _binaria_de(mask_path, base_im.size)
        if binaria is None or etapa in ("tudo", "prato", "mascara"):
            _bruto, binaria, limiar, fracao = preparar_mascara(base_im)
            print("MASCARA limiar=%.2f fracao=%.3f" % (limiar, fracao), flush=True)
            _salvar(_mascara_rgb(binaria), mask_path)
            _sobrepor(base_im, binaria, previa)
            print("MASCARA_OK %s" % previa, flush=True)

        if etapa in ("tudo", "prato"):
            prato_im, zona_prato = produzir_prato(
                cliente, motor, base_im, binaria, prato_path, estilo, troca,
            )
            zona_prato_path = mask_path.replace("-mascara.png", "-prato-zona.png")
            colagem.gravar_zona(zona_prato, zona_prato_path)
            diff_prato = colagem.teste_pixel(base_path, prato_path, zona_prato_path)
            print("PRATO_OK pixel=%d" % diff_prato, flush=True)
            if diff_prato != 0:
                raise SystemExit("prato alterou o cenario: %d" % diff_prato)
            if etapa == "prato":
                return {"id": esc["id"], "etapa": etapa, "prato": prato_path, "pixel_prato": diff_prato}
        elif etapa == "pose":
            if not os.path.isfile(prato_path):
                raise SystemExit("prato ausente: %s" % prato_path)
            prato_im = _rgb(prato_path)
        else:
            prato_im = None

        if etapa == "prato":
            return {"id": esc["id"], "etapa": etapa}

        esq_path = os.path.join(pasta, "esqueletos", esc["id"] + ".json")
        pessoa = None
        nota = None
        if etapa == "pose" and os.path.isfile(esq_path):
            with open(esq_path, encoding="utf-8") as f:
                guardado = json.load(f)
            pessoa = guardado.get("antes") or (guardado.get("people") or [None])[0]
            nota = guardado.get("confianca")
        if pessoa is None:
            pessoa, nota, _pid, _seg = extrair_esqueleto(cliente, motor, base_path, troca)
            with open(esq_path, "w", encoding="utf-8") as f:
                json.dump({
                    "canvas_width": base_im.size[0],
                    "canvas_height": base_im.size[1],
                    "confianca": nota,
                    "antes": pessoa,
                    "people": [pessoa],
                }, f, ensure_ascii=False)
        else:
            try:
                esqueleto.exigir_confianca(pessoa)
            except esqueleto.EsqueletoSemConfianca:
                raise SystemExit("esqueleto sem confiança")

        pedido = esqueleto.graus_pedidos(esc["pose"].get("deslocamento"))
        pessoa_nova = esqueleto.aplicar_deslocamento(pessoa, esc["pose"].get("deslocamento"))
        angulo_antes = esqueleto.angulo_cabeca(pessoa)
        if junta.startswith("cabeca."):
            delta_esq = esqueleto.delta_angulo(angulo_antes, esqueleto.angulo_cabeca(pessoa_nova))
            print("ESQUELETO delta=%+.2f pedido=%+d" % (delta_esq, pedido), flush=True)
            if (pedido > 0 and delta_esq <= 0) or (pedido < 0 and delta_esq >= 0) or abs(delta_esq - pedido) > 1.5:
                raise SystemExit("esqueleto nao girou o pedido: delta %+.2f pedido %+d" % (delta_esq, pedido))
        sobre = os.path.join(pasta, "esqueletos", esc["id"] + "-sobre.png")
        _sobre_palito(base_im, pessoa_nova, sobre)
        print("ESQUELETO_OK %s" % sobre, flush=True)
        with open(esq_path, "w", encoding="utf-8") as f:
            json.dump({
                "canvas_width": base_im.size[0],
                "canvas_height": base_im.size[1],
                "confianca": nota,
                "antes": pessoa,
                "depois": pessoa_nova,
                "people": [pessoa_nova],
            }, f, ensure_ascii=False)
        if etapa == "esqueleto":
            return {"id": esc["id"], "etapa": etapa, "esqueleto": esq_path}

        mestre_path = _juntar(pasta, mestre_relativo(plano, esc["sequencia"].get("personagem")))
        if not os.path.isfile(mestre_path):
            raise SystemExit("mestre ausente: %s" % mestre_path)
        with Image.open(mestre_path) as im:
            mestre = _quadrada(im)
        print("MESTRE %s" % (mestre.size,), flush=True)
        pescoco = esqueleto.pontos(pessoa.get("pose_keypoints_2d"))
        silhueta = None
        if len(pescoco) > 1:
            # So o vulto maior. A mascara da cena tambem cobre o rebanho,
            # e um componente grudado aumentaria o recorte alem da pessoa.
            bruto = matting.matte(base_im)
            limiar_pessoa, _fracao_pessoa = matting.escolher_limiar(bruto)
            so_pessoa = matting.mascara_grande(bruto >= limiar_pessoa)
            if so_pessoa is not None:
                so_pessoa = matting._fechar_bool(so_pessoa, 4)
                silhueta = matting.mascara_do_corpo(so_pessoa, pescoco[1, 0], pescoco[1, 1])
        positivo, negativo = _prompt_pose(estilo, esc["pose"].get("deslocamento"), negativo_roteiro)
        max_w, max_h = 512, 768
        tentativas = []
        aceite = None
        for denoise in wf.DENOISE_PROVA:
            if denoise - wf.DENOISE_TETO > 1e-6:
                break
            try:
                pacote = _montar_trabalho(base_im, pessoa_nova, silhueta, max_w, max_h)
            except RuntimeError as e:
                raise SystemExit(str(e))
            pacote["mestre"] = mestre
            pacote["prato_path"] = prato_path
            pacote["angulo_antes"] = angulo_antes
            print("CAIXA %s trabalho %s" % (pacote["caixa"], pacote["trabalho"]), flush=True)
            try:
                tentativa = _tentar(
                    cliente, motor, troca, base_im, prato_im, base_im, pacote,
                    positivo, negativo, wf.SEMENTE_PROVA, denoise, esc["id"], pasta,
                )
            except ErroComfy as e:
                if _oom(e) and (max_w, max_h) != (512, 512):
                    print("OOM; desco o lado maior para 512", flush=True)
                    max_w, max_h = 512, 512
                    liberar(cliente)
                    pacote = _montar_trabalho(base_im, pessoa_nova, silhueta, max_w, max_h)
                    pacote["mestre"] = mestre
                    pacote["prato_path"] = prato_path
                    pacote["angulo_antes"] = angulo_antes
                    tentativa = _tentar(
                        cliente, motor, troca, base_im, prato_im, base_im, pacote,
                        positivo, negativo, wf.SEMENTE_PROVA, denoise, esc["id"], pasta,
                    )
                else:
                    raise
            tentativas.append({k: v for k, v in tentativa.items() if k not in ("imagem", "zona", "palito")})
            if esqueleto.gesto_apareceu(tentativa["delta"], pedido, minimo=2.0):
                aceite = tentativa
                aceite["caixa"] = pacote["caixa"]
                aceite["trabalho"] = pacote["trabalho"]
                break
        gesto_ok = aceite is not None
        if aceite is None:
            mesmas = [t for t in tentativas if (pedido > 0 and t["delta"] > 0) or (pedido < 0 and t["delta"] < 0)]
            pool = mesmas or tentativas
            if not pool:
                raise SystemExit("nenhuma tentativa de pose")
            melhor_delta = max(pool, key=lambda t: abs(t["delta"]))
            # a imagem do melhor ja foi gravada em tentativas; reler
            nome = "%s-denoise%03d.png" % (esc["id"], int(round(melhor_delta["denoise"] * 100)))
            caminho_melhor = os.path.join(pasta, "tentativas", nome)
            aceite = dict(melhor_delta)
            aceite["imagem"] = _rgb(caminho_melhor)
            zona_nome = "%s-denoise%03d-mascara.png" % (esc["id"], int(round(melhor_delta["denoise"] * 100)))
            with Image.open(os.path.join(pasta, "tentativas", zona_nome)) as zm:
                aceite["zona"] = np.array(zm.convert("L")) > 0
            aceite["palito"] = None
            aceite["caixa"] = pacote["caixa"]
            aceite["trabalho"] = pacote["trabalho"]
            print("GESTO_FRACO melhor_delta=%+.2f denoise=%.2f" % (melhor_delta["delta"], melhor_delta["denoise"]), flush=True)
        else:
            print("POSE_OK denoise=%.2f delta=%+.2f" % (aceite["denoise"], aceite["delta"]), flush=True)

        pose_png = os.path.join(pasta, "poses", esc["id"] + ".png")
        lado = os.path.join(pasta, "poses", esc["id"] + "-lado-a-lado.png")
        zona_png = os.path.join(pasta, "poses", esc["id"] + "-mascara.png")
        _salvar(aceite["imagem"], pose_png)
        colagem.gravar_zona(aceite["zona"], zona_png)
        diff = colagem.teste_pixel(prato_path, pose_png, zona_png)
        print("PIXEL %d" % diff, flush=True)
        if diff != 0:
            raise SystemExit("teste de pixel falhou: %d" % diff)
        _salvar(colagem.lado_a_lado(base_im, aceite["imagem"]), lado)
        if aceite.get("palito") is not None:
            _salvar(aceite["palito"], os.path.join(pasta, "esqueletos", esc["id"] + ".pose.png"))
        relatorio = {
            "id": esc["id"],
            "deslocamento": esc["pose"].get("deslocamento"),
            "denoise": aceite["denoise"],
            "seed": wf.SEMENTE_PROVA,
            "passos": wf.PASSOS,
            "cfg": wf.CFG,
            "sampler": wf.SAMPLER,
            "scheduler": wf.SCHEDULER,
            "openpose_strength": wf.CN_FORCA,
            "openpose_end": wf.CN_FIM,
            "ip_adapter": wf.IP_PESO,
            "tempo_pose_s": aceite["tempo_pose_s"],
            "teste_pixel": diff,
            "gesto_ok": gesto_ok,
            "delta_graus": aceite["delta"],
            "pedido_graus": pedido,
            "caixa": {"x": aceite["caixa"][0], "y": aceite["caixa"][1], "w": aceite["caixa"][2], "h": aceite["caixa"][3]},
            "trabalho": {"w": aceite["trabalho"][0], "h": aceite["trabalho"][1]},
            "prompt_id": aceite.get("prompt_id"),
            "cpu_vae": True,
            "tentativas": tentativas,
            "lado_a_lado": lado,
            "pose": pose_png,
        }
        with open(os.path.join(pasta, "poses", esc["id"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(relatorio, f, ensure_ascii=False, indent=2)
        print("RELATORIO denoise=%.2f tempo=%.1fs pixel=%d gesto=%s" % (
            aceite["denoise"], aceite["tempo_pose_s"], diff, "sim" if gesto_ok else "nao",
        ), flush=True)
        print("LADO %s" % lado, flush=True)
        return relatorio
    finally:
        if motor is not None and etapa in ("tudo", "pose"):
            _desligar(motor)
        elif motor is not None and etapa in ("prato", "esqueleto"):
            print("MOTOR_MANTER", flush=True)


def main(argv):
    if len(argv) < 2:
        raise SystemExit("uso: py -3 -m app.prova_pose PASTA [mascara|prato|esqueleto|pose|tudo]")
    pasta = argv[1]
    etapa = argv[2] if len(argv) > 2 else "tudo"
    if etapa not in ("mascara", "prato", "esqueleto", "pose", "tudo"):
        raise SystemExit("etapa desconhecida: %s" % etapa)
    provar(pasta, etapa)


if __name__ == "__main__":
    main(sys.argv)
