# -*- coding: utf-8 -*-
"""Importador do roteiro Markdown.

O arquivo manda no tamanho. Nao ha teto de poses, de cenas nem de
duracao: 2000 poses alongam o video e a fila, sem truncar, sem recusar
e sem virar aviso de erro. Twos, acento e respiro so preenchem a celula
de quadros quando ela vem vazia. Numero escrito na linha vale como esta.

O que o importador recusa e conta que nao fecha, rotulo desconhecido,
arquivo que falta e deslocamento fora do vocabulario do corpo. Nao
inventa conteudo para tapar buraco.
"""
import os
import re
import unicodedata

_CICLOS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ciclos")

_ORDEM_CAB = (
    "estilo_visual", "prompt_estilo", "negativo", "duracao_alvo_s", "fps",
    "cadencia_padrao", "acabamento", "fibras", "grao", "blend", "textura",
    "narracao", "regras",
)
_ORDEM_CENA = ("momento", "base", "prato", "acao")
_ORDEM_SEQ = ("personagem", "cadencia", "ciclo", "repeticoes")
_ORDEM_FECHO = ("duracao_s", "total_poses", "risco_mao")
_ORDEM_FIM = ("duracao_total_s", "total_poses")

_JUNTAS = (
    "cabeca.giro", "cabeca.inclina", "tronco.giro",
    "braco_esq.ombro", "braco_esq.cotovelo",
    "braco_dir.ombro", "braco_dir.cotovelo",
    "perna_esq.quadril", "perna_esq.joelho",
    "perna_dir.quadril", "perna_dir.joelho",
)
_NIVEL = {"baixo": 0, "medio": 1, "alto": 2}


def _nivel_max(a, b):
    return a if _NIVEL[a] >= _NIVEL[b] else b


def _sem_acento(texto):
    norm = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in norm if not unicodedata.combining(c))


def _sinal(n):
    return "%+d" % int(n)


def frase_humana(deslocamento):
    """O que a conferencia mostra. Nao e prompt de sampler."""
    d = deslocamento
    if d == "igual":
        return "repete a pose anterior"
    if d == "palpebra.fecha":
        return "palpebra fecha"
    if d == "palpebra.abre":
        return "palpebra abre"
    m = re.match(r"^respiracao\s+([+-]?\d+)$", d)
    if m:
        return "respiracao %s" % _sinal(int(m.group(1)))
    m = re.match(r"^ciclo\.caminhada\s+(\d+)$", d)
    if m:
        return "passo %s do ciclo de caminhada" % m.group(1)
    m = re.match(r"^desloca\s+([+-]?\d+)\s+([+-]?\d+)$", d)
    if m:
        return "desloca %s %s px" % (_sinal(int(m.group(1))), _sinal(int(m.group(2))))
    m = re.match(r"^gira\s+([+-]?\d+)$", d)
    if m:
        return "gira o recorte %s graus" % _sinal(int(m.group(1)))
    m = re.match(r"^([a-z_.]+)\s+([+-]?\d+)$", d)
    if m and m.group(1) in _JUNTAS:
        return "%s %s graus" % (m.group(1).replace(".", " ").replace("_", " "), _sinal(int(m.group(2))))
    return d


def _carregar_ciclo(nome):
    if nome == "nenhum":
        return None
    caminho = os.path.join(_CICLOS_DIR, nome + ".json")
    if not os.path.isfile(caminho):
        return None
    import json
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def _passos_do_ciclo(dados):
    achados = {}
    for item in dados.get("passos") or []:
        if isinstance(item, dict) and "passo" in item:
            achados[int(item["passo"])] = item.get("deslocamentos") or []
        elif isinstance(item, int):
            achados[int(item)] = []
    return achados


class _Imp:
    def __init__(self, nome):
        self.nome = nome
        self.erros = []
        self.avisos = []

    def erro(self, linha, mensagem):
        self.erros.append({"arquivo": self.nome, "linha": linha, "mensagem": mensagem})

    def aviso(self, linha, mensagem):
        self.avisos.append({"arquivo": self.nome, "linha": linha, "mensagem": mensagem})


def _norm_desloc(texto):
    return (texto or "").replace("\u2212", "-").strip()


def _caminho_seguro(pasta, relativo, imp, linha):
    bruto = (relativo or "").strip().replace("\\", "/")
    if not bruto:
        imp.erro(linha, "caminho vazio")
        return None
    if bruto.startswith("/") or re.match(r"^[A-Za-z]:", bruto):
        imp.erro(linha, "caminho absoluto nao e aceito: %s" % bruto)
        return None
    partes = [p for p in bruto.split("/") if p not in ("", ".")]
    if any(p == ".." for p in partes):
        imp.erro(linha, "caminho sai da pasta do projeto: %s" % bruto)
        return None
    if pasta is None:
        return bruto
    cheio = os.path.abspath(os.path.join(pasta, *partes))
    base = os.path.abspath(pasta)
    if os.path.commonpath([base, cheio]) != base:
        imp.erro(linha, "caminho sai da pasta do projeto: %s" % bruto)
        return None
    if not os.path.isfile(cheio):
        imp.erro(linha, "arquivo ausente: %s" % bruto)
        return None
    return bruto


def _ler_campos(imp, linhas, i, ordem, obrigatorios):
    """Le bullets '- chave: valor' enquanto forem campos desta ordem.

    Devolve (mapa, indice da primeira linha que nao e campo).
    """
    vistos = []
    mapa = {}
    n = len(linhas)
    while i < n:
        num, texto = linhas[i]
        if not texto.strip():
            i += 1
            continue
        m = re.match(r"^-\s+([^:]+):\s*(.*)$", texto)
        if not m:
            break
        chave = m.group(1).strip().lower()
        valor = m.group(2).strip()
        if chave not in ordem:
            imp.erro(num, "rotulo desconhecido: %s" % chave)
            i += 1
            continue
        if chave in mapa:
            imp.erro(num, "rotulo repetido: %s" % chave)
            i += 1
            continue
        if vistos and ordem.index(chave) < ordem.index(vistos[-1]):
            imp.erro(num, "rotulo fora de ordem: %s" % chave)
        vistos.append(chave)
        mapa[chave] = (valor, num)
        i += 1
    for chave in obrigatorios:
        if chave not in mapa:
            onde = linhas[min(i, n - 1)][0] if linhas else 1
            imp.erro(onde, "falta %s" % chave)
    return mapa, i


def _inteiro(imp, linha, texto, o_que):
    if not re.fullmatch(r"[+-]?\d+", texto or ""):
        imp.erro(linha, "%s nao e inteiro: %s" % (o_que, texto or ""))
        return None
    return int(texto)


def _numero(imp, linha, texto, o_que):
    bruto = (texto or "").strip().replace(",", ".")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", bruto):
        imp.erro(linha, "%s nao e numero: %s" % (o_que, texto or ""))
        return None
    return float(bruto)


def _conta_fecha(escrito, quadros):
    if escrito is None:
        return False
    return abs(float(escrito) * 24.0 - float(quadros)) <= 1.0


def conferir(texto, pasta=None, nome_arquivo="roteiro.md"):
    """Le o markdown e devolve o que entendeu, com erros por linha.

    pasta=None nao olha o disco (teste de estrutura). A tela passa a
    pasta do projeto e ai arquivo ausente vira erro.
    """
    imp = _Imp(nome_arquivo)
    bruto = texto or ""
    if bruto.startswith("\ufeff"):
        bruto = bruto[1:]
    linhas = [(n, s) for n, s in enumerate(bruto.splitlines(), 1)]
    if not any(s.strip() for _, s in linhas):
        imp.erro(1, "roteiro vazio")
        return _saida(imp, None)

    i = 0
    n = len(linhas)
    while i < n and not linhas[i][1].strip():
        i += 1
    num, texto_l = linhas[i]
    m = re.match(r"^#\s+(.+)$", texto_l)
    if not m or texto_l.startswith("##"):
        imp.erro(num, "falta o titulo (# Titulo)")
        titulo = ""
    else:
        titulo = m.group(1).strip()
        if not titulo:
            imp.erro(num, "falta o titulo")
        i += 1

    cab, i = _ler_campos(imp, linhas, i, _ORDEM_CAB, ("prompt_estilo", "duracao_alvo_s", "acabamento"))
    cabecalho = _montar_cabecalho(imp, cab)
    for chave in ("textura", "narracao"):
        if chave in cab and (cab[chave][0] or "").strip():
            seguro = _caminho_seguro(pasta, cab[chave][0], imp, cab[chave][1])
            if seguro:
                cabecalho[chave] = seguro

    while i < n and not linhas[i][1].strip():
        i += 1
    if i >= n or _sem_acento(linhas[i][1]).strip().lower() != "## personagens":
        onde = linhas[i][0] if i < n else (linhas[-1][0] if linhas else 1)
        imp.erro(onde, "falta a secao ## Personagens")
        personagens = []
    else:
        i += 1
        personagens, i = _ler_personagens(imp, linhas, i, pasta)

    if not personagens:
        onde = linhas[min(i, n - 1)][0] if linhas else 1
        imp.erro(onde, "nenhum personagem")

    cenas = []
    while i < n:
        while i < n and not linhas[i][1].strip():
            i += 1
        if i >= n:
            break
        num, texto_l = linhas[i]
        if _sem_acento(texto_l).strip().lower() == "## resumo":
            break
        m = re.match(r"^##\s+Cena\s+(\d+)\s+[\u2014\u2013\-]\s+(.+)$", texto_l)
        if not m:
            imp.erro(num, "secao inesperada: %s" % texto_l.strip())
            i += 1
            continue
        numero = int(m.group(1))
        esperado = len(cenas) + 1
        if numero != esperado:
            imp.erro(num, "cena %s fora de ordem (esperado %s)" % (numero, esperado))
        i += 1
        cena, i = _ler_cena(imp, linhas, i, numero, m.group(2).strip(), personagens, cabecalho, pasta)
        cenas.append(cena)

    if not cenas:
        onde = linhas[min(i, n - 1)][0] if linhas else 1
        imp.erro(onde, "nenhuma cena")

    while i < n and not linhas[i][1].strip():
        i += 1
    if i >= n or _sem_acento(linhas[i][1]).strip().lower() != "## resumo":
        onde = linhas[i][0] if i < n else (linhas[-1][0] if linhas else 1)
        imp.erro(onde, "falta ## Resumo")
        resumo = {}
    else:
        i += 1
        resumo, i = _ler_resumo(imp, linhas, i, cenas)

    while i < n:
        num, texto_l = linhas[i]
        if texto_l.strip():
            imp.erro(num, "texto depois do resumo")
        i += 1

    quadros = sum(c["quadros"] for c in cenas)
    poses = sum(c["total_poses"] for c in cenas)
    exibicoes = sum(c["exibicoes"] for c in cenas)
    if cabecalho.get("duracao_alvo_s") is not None and cenas:
        if not _conta_fecha(cabecalho["duracao_alvo_s"], quadros):
            linha_alvo = cab.get("duracao_alvo_s", ("", 1))[1]
            imp.erro(
                linha_alvo,
                "duracao_alvo_s escrito %s, contado %s (%s quadros)"
                % (cabecalho["duracao_alvo_s"], _segundos(quadros), quadros),
            )

    plano = {
        "titulo": titulo,
        "cabecalho": cabecalho,
        "personagens": personagens,
        "cenas": cenas,
        "totais": {
            "cenas": len(cenas),
            "poses": poses,
            "exibicoes": exibicoes,
            "quadros": quadros,
            "duracao_s": quadros / 24.0 if cenas else 0.0,
        },
        "resumo_escrito": resumo,
    }
    return _saida(imp, plano)


def _saida(imp, plano):
    return {
        "ok": not imp.erros,
        "erros": imp.erros,
        "avisos": imp.avisos,
        "plano": plano,
    }


def _segundos(quadros):
    texto = "%.4f" % (quadros / 24.0)
    return texto.rstrip("0").rstrip(".")


def _montar_cabecalho(imp, cab):
    def val(chave):
        item = cab.get(chave)
        return item[0] if item else None

    def linha(chave):
        item = cab.get(chave)
        return item[1] if item else 1

    fps = 24
    if "fps" in cab:
        n = _inteiro(imp, linha("fps"), val("fps"), "fps")
        if n is not None and n != 24:
            imp.erro(linha("fps"), "fps so pode ser 24")
        elif n == 24:
            fps = 24
    cadencia = "twos"
    if "cadencia_padrao" in cab:
        c = (val("cadencia_padrao") or "").strip().lower()
        if c not in ("twos", "threes"):
            imp.erro(linha("cadencia_padrao"), "cadencia_padrao so pode ser twos ou threes")
        else:
            cadencia = c
    acabamento = (val("acabamento") or "").strip().lower()
    if "acabamento" in cab and acabamento not in ("papel", "nenhum"):
        imp.erro(linha("acabamento"), "acabamento so pode ser papel ou nenhum")
    prompt = val("prompt_estilo") or ""
    if "prompt_estilo" in cab and not prompt:
        imp.erro(linha("prompt_estilo"), "falta o prompt_estilo")
    duracao = None
    if "duracao_alvo_s" in cab:
        duracao = _numero(imp, linha("duracao_alvo_s"), val("duracao_alvo_s"), "duracao_alvo_s")
        if duracao is not None and duracao < 0:
            imp.erro(linha("duracao_alvo_s"), "duracao_alvo_s negativa")
    if acabamento == "papel" and "textura" not in cab:
        for chave in ("fibras", "grao", "blend"):
            if chave not in cab:
                imp.erro(linha("acabamento"), "acabamento papel sem textura pede %s" % chave)
            else:
                num = _numero(imp, linha(chave), val(chave), chave)
                if num is not None and not (0 <= num <= 1):
                    imp.erro(linha(chave), "%s fora de 0 a 1" % chave)
    return {
        "estilo_visual": val("estilo_visual") or "",
        "prompt_estilo": prompt,
        "negativo": val("negativo") or "",
        "duracao_alvo_s": duracao,
        "fps": fps,
        "cadencia_padrao": cadencia,
        "acabamento": acabamento,
        "fibras": val("fibras"),
        "grao": val("grao"),
        "blend": val("blend"),
        "textura": val("textura") or "",
        "narracao": val("narracao") or "",
        "regras": val("regras") or "",
    }


def _ler_personagens(imp, linhas, i, pasta):
    personagens = []
    n = len(linhas)
    atual = None
    while i < n:
        num, texto = linhas[i]
        if not texto.strip():
            i += 1
            continue
        if texto.startswith("#"):
            break
        sub = re.match(r"^\s+-\s+([^:]+):\s*(.*)$", texto)
        topo = re.match(r"^-\s+([^:]+):\s*(.*)$", texto)
        if sub and atual is not None:
            chave = sub.group(1).strip().lower()
            valor = sub.group(2).strip()
            if chave == "corpo":
                if atual.get("corpo"):
                    imp.erro(num, "rotulo repetido: corpo")
                elif valor not in ("humanoide", "outro"):
                    imp.erro(num, "corpo so pode ser humanoide ou outro")
                else:
                    atual["corpo"] = valor
                    atual["linha_corpo"] = num
            elif chave == "mestre":
                if atual.get("mestre"):
                    imp.erro(num, "rotulo repetido: mestre")
                else:
                    atual["mestre"] = _caminho_seguro(pasta, valor, imp, num) or valor
                    atual["linha_mestre"] = num
            else:
                imp.erro(num, "rotulo desconhecido: %s" % chave)
            i += 1
            continue
        if topo:
            if atual is not None:
                _fechar_personagem(imp, atual)
            atual = {
                "nome": topo.group(1).strip(),
                "descricao": topo.group(2).strip(),
                "corpo": "",
                "mestre": "",
                "linha": num,
            }
            if not atual["nome"]:
                imp.erro(num, "falta o nome do personagem")
            if not atual["descricao"]:
                imp.erro(num, "falta a descricao de %s" % (atual["nome"] or "o personagem"))
            personagens.append(atual)
            i += 1
            continue
        imp.erro(num, "linha inesperada em Personagens")
        i += 1
    if atual is not None:
        _fechar_personagem(imp, atual)
    nomes = [p["nome"] for p in personagens]
    if len(nomes) != len(set(nomes)):
        imp.erro(personagens[-1]["linha"] if personagens else 1, "personagem repetido")
    return personagens, i


def _fechar_personagem(imp, atual):
    if not atual.get("corpo"):
        imp.erro(atual["linha"], "falta corpo de %s" % atual["nome"])
    if not atual.get("mestre"):
        imp.erro(atual["linha"], "falta mestre de %s" % atual["nome"])


def _ler_cena(imp, linhas, i, numero, titulo, personagens, cabecalho, pasta):
    campos, i = _ler_campos(imp, linhas, i, _ORDEM_CENA, _ORDEM_CENA)
    base = ""
    prato = ""
    if "base" in campos:
        base = _caminho_seguro(pasta, campos["base"][0], imp, campos["base"][1]) or campos["base"][0]
    if "prato" in campos:
        prato = _caminho_seguro(pasta, campos["prato"][0], imp, campos["prato"][1]) or campos["prato"][0]
    sequencias = []
    n = len(linhas)
    while i < n:
        while i < n and not linhas[i][1].strip():
            i += 1
        if i >= n:
            break
        num, texto = linhas[i]
        if texto.startswith("## ") or texto.startswith("##\t"):
            break
        if re.match(r"^-\s+duracao_s\s*:", texto):
            break
        m = re.match(r"^###\s+Sequ[eê]ncia\s+(\d+)\.(\d+)\s+[\u2014\u2013\-]\s+(.+)$", texto, re.I)
        if not m:
            imp.erro(num, "esperava uma sequencia (### Sequencia %s.N)" % numero)
            i += 1
            continue
        if int(m.group(1)) != numero or int(m.group(2)) != len(sequencias) + 1:
            imp.erro(num, "sequencia %s.%s fora de ordem" % (m.group(1), m.group(2)))
        i += 1
        seq, i = _ler_sequencia(
            imp, linhas, i, "%s.%s" % (numero, len(sequencias) + 1),
            m.group(3).strip(), personagens, cabecalho,
        )
        sequencias.append(seq)
    if not sequencias:
        onde = linhas[min(i, n - 1)][0] if linhas else 1
        imp.erro(onde, "cena %s sem sequencia" % numero)
    fecho, i = _ler_campos(imp, linhas, i, _ORDEM_FECHO, _ORDEM_FECHO)
    quadros = sum(s["quadros"] for s in sequencias)
    poses = sum(s["total_poses"] for s in sequencias)
    exibicoes = sum(s["exibicoes"] for s in sequencias)
    risco = "baixo"
    for s in sequencias:
        risco = _nivel_max(risco, s["risco"])
    duracao_escrita = None
    if "duracao_s" in fecho:
        duracao_escrita = _numero(imp, fecho["duracao_s"][1], fecho["duracao_s"][0], "duracao_s")
        if duracao_escrita is not None and not _conta_fecha(duracao_escrita, quadros):
            imp.erro(
                fecho["duracao_s"][1],
                "duracao_s escrito %s, contado %s (%s quadros)"
                % (fecho["duracao_s"][0], _segundos(quadros), quadros),
            )
    if "total_poses" in fecho:
        declarado = _inteiro(imp, fecho["total_poses"][1], fecho["total_poses"][0], "total_poses")
        if declarado is not None and declarado != poses:
            imp.erro(
                fecho["total_poses"][1],
                "total_poses escrito %s, contado %s" % (declarado, poses),
            )
    risco_escrito = ""
    if "risco_mao" in fecho:
        risco_escrito = (fecho["risco_mao"][0] or "").strip().lower()
        if risco_escrito not in _NIVEL:
            imp.erro(fecho["risco_mao"][1], "risco_mao so pode ser baixo, medio ou alto")
        elif risco_escrito != risco:
            imp.erro(
                fecho["risco_mao"][1],
                "risco_mao escrito %s, calculado %s" % (risco_escrito, risco),
            )
    return {
        "numero": numero,
        "titulo": titulo,
        "momento": campos.get("momento", ("", 0))[0],
        "base": base,
        "prato": prato,
        "acao": campos.get("acao", ("", 0))[0],
        "sequencias": sequencias,
        "quadros": quadros,
        "total_poses": poses,
        "exibicoes": exibicoes,
        "duracao_s": quadros / 24.0,
        "risco_mao": risco,
        "risco_escrito": risco_escrito,
    }, i


def _ler_sequencia(imp, linhas, i, numero, nome, personagens, cabecalho):
    campos, i = _ler_campos(imp, linhas, i, _ORDEM_SEQ, ("personagem", "ciclo", "repeticoes"))
    cadencia = cabecalho.get("cadencia_padrao") or "twos"
    if "cadencia" in campos:
        c = (campos["cadencia"][0] or "").strip().lower()
        if c not in ("twos", "threes"):
            imp.erro(campos["cadencia"][1], "cadencia so pode ser twos ou threes")
        else:
            cadencia = c
    ciclo = (campos.get("ciclo", ("", 0))[0] or "").strip().lower()
    dados_ciclo = None
    if ciclo and ciclo != "nenhum":
        dados_ciclo = _carregar_ciclo(ciclo)
        if dados_ciclo is None:
            imp.erro(campos["ciclo"][1], "ciclo desconhecido: %s" % ciclo)
    reps = 1
    if "repeticoes" in campos:
        nrep = _inteiro(imp, campos["repeticoes"][1], campos["repeticoes"][0], "repeticoes")
        if nrep is not None:
            if nrep < 1:
                imp.erro(campos["repeticoes"][1], "repeticoes menor que 1")
            else:
                reps = nrep
    nome_pessoa = campos.get("personagem", ("", 0))[0]
    corpo = ""
    linha_pessoa = campos.get("personagem", ("", 0))[1]
    achado = None
    for p in personagens:
        if p["nome"] == nome_pessoa:
            achado = p
            break
    if nome_pessoa and achado is None:
        imp.erro(linha_pessoa, "personagem desconhecido: %s" % nome_pessoa)
    elif achado is not None:
        corpo = achado.get("corpo") or ""
    n = len(linhas)
    while i < n and not linhas[i][1].strip():
        i += 1
    if i >= n or not linhas[i][1].strip().startswith("|"):
        onde = linhas[i][0] if i < n else linhas[-1][0]
        imp.erro(onde, "falta a tabela de poses")
        poses = []
    else:
        poses, i = _ler_tabela(imp, linhas, i, cadencia, corpo, dados_ciclo, ciclo)
    _avisar_acento(imp, poses, reps)
    quadros, total_poses, exibicoes = _contas_seq(poses, reps)
    risco = _risco_seq(poses, reps, corpo, dados_ciclo)
    return {
        "numero": numero,
        "nome": nome,
        "personagem": nome_pessoa,
        "corpo": corpo,
        "cadencia": cadencia,
        "ciclo": ciclo or "nenhum",
        "repeticoes": reps,
        "poses": poses,
        "quadros": quadros,
        "total_poses": total_poses,
        "exibicoes": exibicoes,
        "risco": risco,
    }, i


def _ler_tabela(imp, linhas, i, cadencia, corpo, dados_ciclo, ciclo):
    num, cab = linhas[i]
    celulas = _celulas(cab)
    chaves = [c.lower() for c in celulas]
    if "pose" not in chaves or "deslocamento" not in chaves:
        imp.erro(num, "tabela precisa das colunas pose e deslocamento")
    tem_quadros = "quadros" in chaves
    i += 1
    poses = []
    n = len(linhas)
    passo = 2 if cadencia == "twos" else 3
    while i < n:
        num, texto = linhas[i]
        if not texto.strip():
            i += 1
            continue
        if not texto.strip().startswith("|"):
            break
        if re.match(r"^\|\s*-+", texto.strip()):
            i += 1
            continue
        cols = _celulas(texto)
        mapa = {}
        for k, chave in enumerate(chaves):
            mapa[chave] = cols[k] if k < len(cols) else ""
        indice = _inteiro(imp, num, mapa.get("pose", ""), "pose")
        bruto = _norm_desloc(mapa.get("deslocamento", ""))
        quadros_txt = (mapa.get("quadros") or "").strip() if tem_quadros else ""
        if quadros_txt == "":
            quadros = passo
            explicito = False
        else:
            quadros = _inteiro(imp, num, quadros_txt, "quadros")
            explicito = True
            if quadros is not None and quadros < 1:
                imp.erro(num, "quadros menor que 1")
                quadros = None
        desloc, gera = _validar_desloc(imp, num, bruto, corpo, dados_ciclo, ciclo)
        if indice is not None:
            esperado = 0 if not poses else poses[-1]["indice"] + 1
            if not poses and indice not in (0, 1):
                imp.erro(num, "a primeira pose da tabela e 0 ou 1")
            elif poses and indice != esperado:
                imp.erro(num, "pose %s fora de ordem (esperado %s)" % (indice, esperado))
            if indice == 0 and desloc != "igual":
                imp.erro(num, "pose 0 so pode ser igual")
        poses.append({
            "indice": indice if indice is not None else -1,
            "deslocamento": desloc or bruto,
            "quadros": quadros if quadros is not None else passo,
            "quadros_explicitos": explicito,
            "gera": bool(gera) and indice != 0,
            "linha": num,
            "frase": frase_humana(desloc or bruto),
        })
        i += 1
    if not poses:
        imp.erro(num, "tabela de poses vazia")
    return poses, i


def _celulas(linha):
    texto = linha.strip()
    if texto.startswith("|"):
        texto = texto[1:]
    if texto.endswith("|"):
        texto = texto[:-1]
    return [c.strip() for c in texto.split("|")]


def _validar_desloc(imp, linha, bruto, corpo, dados_ciclo, ciclo):
    if not bruto:
        imp.erro(linha, "falta o deslocamento")
        return "", False
    if bruto == "igual":
        return bruto, False
    if bruto in ("palpebra.fecha", "palpebra.abre"):
        if corpo == "outro":
            imp.erro(linha, "este deslocamento inventaria uma pose")
            return bruto, False
        return bruto, True
    m = re.match(r"^respiracao\s+([+-]?\d+)$", bruto)
    if m:
        n = int(m.group(1))
        if corpo == "outro":
            imp.erro(linha, "este deslocamento inventaria uma pose")
        elif not 1 <= abs(n) <= 8 or n == 0:
            imp.erro(linha, "respiracao pede de 1 a 8")
        return "respiracao %s" % _sinal(n), corpo != "outro"
    m = re.match(r"^ciclo\.caminhada\s+(\d+)$", bruto)
    if m:
        passo = int(m.group(1))
        if corpo == "outro":
            imp.erro(linha, "este deslocamento inventaria uma pose")
        elif ciclo != "caminhada":
            imp.erro(linha, "ciclo.caminhada pede ciclo: caminhada")
        elif dados_ciclo is None or passo not in _passos_do_ciclo(dados_ciclo):
            imp.erro(linha, "passo %s nao existe no ciclo caminhada" % passo)
        return "ciclo.caminhada %s" % passo, corpo != "outro"
    m = re.match(r"^desloca\s+([+-]?\d+)\s+([+-]?\d+)$", bruto)
    if m:
        x, y = int(m.group(1)), int(m.group(2))
        if corpo != "outro":
            imp.erro(linha, "este deslocamento inventaria uma pose")
        elif abs(x) > 24 or abs(y) > 24:
            imp.erro(linha, "deslocamento grande demais para uma pose. Divida a linha.")
        return "desloca %s %s" % (_sinal(x), _sinal(y)), corpo == "outro"
    m = re.match(r"^gira\s+([+-]?\d+)$", bruto)
    if m:
        n = int(m.group(1))
        if corpo != "outro":
            imp.erro(linha, "este deslocamento inventaria uma pose")
        elif abs(n) > 10:
            imp.erro(linha, "giro grande demais para uma pose. Divida a linha.")
        return "gira %s" % _sinal(n), corpo == "outro"
    m = re.match(r"^([a-z0-9_.]+)\s+([+-]?\d+)$", bruto)
    if m and m.group(1) in _JUNTAS:
        junta, n = m.group(1), int(m.group(2))
        if corpo == "outro":
            imp.erro(linha, "este deslocamento inventaria uma pose")
        elif abs(n) > 15:
            imp.erro(linha, "gesto amplo demais: %s %s. Divida a linha." % (junta, _sinal(n)))
        return "%s %s" % (junta, _sinal(n)), corpo != "outro"
    imp.erro(linha, "deslocamento desconhecido: %s" % bruto)
    return bruto, False


def _contas_seq(poses, reps):
    pose0 = 0
    resto = 0
    geradas = 0
    shows = 0
    for p in poses:
        if p["indice"] == 0:
            pose0 += p["quadros"]
        else:
            resto += p["quadros"]
            shows += 1
            if p["gera"]:
                geradas += 1
    return pose0 + resto * reps, geradas, (1 if pose0 else 0) + shows * reps


def _expandir(poses, reps):
    linha = []
    meio = []
    for p in poses:
        if p["indice"] == 0:
            linha.append(p)
        else:
            meio.append(p)
    for _ in range(max(reps, 1)):
        linha.extend(meio)
    return linha


def _avisar_acento(imp, poses, reps):
    linha = _expandir(poses, reps)
    for i, p in enumerate(linha):
        if p["deslocamento"] != "igual":
            continue
        if p["quadros"] not in (4, 5, 6):
            continue
        acumulado = 0
        tem_vida = False
        for q in linha[i + 1:]:
            if q["deslocamento"].startswith("palpebra.") or q["deslocamento"].startswith("respiracao"):
                tem_vida = True
                break
            acumulado += q["quadros"]
            if acumulado >= 12:
                break
        if not tem_vida:
            imp.aviso(p["linha"], "acento de %s quadros sem sinal de vida nos 12 quadros seguintes" % p["quadros"])


def _aplicar_delta(ang, bruto, dados_ciclo):
    m = re.match(r"^(braco_(?:esq|dir)\.ombro)\s+([+-]?\d+)$", bruto or "")
    if m:
        ang[m.group(1)] = ang.get(m.group(1), 0) + int(m.group(2))
        return
    m = re.match(r"^ciclo\.caminhada\s+(\d+)$", bruto or "")
    if not m or not dados_ciclo:
        return
    passos = _passos_do_ciclo(dados_ciclo)
    for pedaco in passos.get(int(m.group(1)), []):
        _aplicar_delta(ang, _norm_desloc(pedaco), None)


def _risco_de_um(bruto):
    if bruto.startswith("perna_") or bruto.startswith("braco_") or bruto.startswith("ciclo."):
        return "medio"
    return "baixo"


def _risco_seq(poses, reps, corpo, dados_ciclo):
    if corpo == "outro":
        return "alto"
    nivel = "baixo"
    ang = {}
    for p in _expandir(poses, reps):
        if not p["gera"]:
            continue
        nivel = _nivel_max(nivel, _risco_de_um(p["deslocamento"]))
        _aplicar_delta(ang, p["deslocamento"], dados_ciclo)
        if any(v > 90 for v in ang.values()):
            nivel = "alto"
    return nivel


def _ler_resumo(imp, linhas, i, cenas):
    n = len(linhas)
    while i < n and not linhas[i][1].strip():
        i += 1
    if i >= n or not linhas[i][1].strip().startswith("|"):
        onde = linhas[i][0] if i < n else (linhas[-1][0] if linhas else 1)
        imp.erro(onde, "falta a tabela do resumo")
        tabela = []
    else:
        num, cab = linhas[i]
        chaves = [c.lower() for c in _celulas(cab)]
        for precisa in ("cena", "titulo", "poses", "segundos", "risco_mao"):
            if precisa not in chaves:
                imp.erro(num, "resumo sem a coluna %s" % precisa)
        i += 1
        tabela = []
        while i < n and linhas[i][1].strip().startswith("|"):
            num, texto = linhas[i]
            if re.match(r"^\|\s*-+", texto.strip()):
                i += 1
                continue
            cols = _celulas(texto)
            mapa = {}
            for k, chave in enumerate(chaves):
                mapa[chave] = cols[k] if k < len(cols) else ""
            tabela.append((num, mapa))
            i += 1
    campos, i = _ler_campos(imp, linhas, i, _ORDEM_FIM, _ORDEM_FIM)
    if len(tabela) != len(cenas):
        onde = tabela[0][0] if tabela else (linhas[min(i, n - 1)][0] if linhas else 1)
        imp.erro(onde, "resumo tem %s cenas, contadas %s" % (len(tabela), len(cenas)))
    for k, cena in enumerate(cenas):
        if k >= len(tabela):
            break
        num, mapa = tabela[k]
        if str(mapa.get("cena", "")).strip() != str(cena["numero"]):
            imp.erro(num, "resumo cena %s, contada %s" % (mapa.get("cena"), cena["numero"]))
        if mapa.get("titulo", "").strip() != cena["titulo"]:
            imp.erro(num, "titulo do resumo nao e o da cena %s" % cena["numero"])
        poses = _inteiro(imp, num, mapa.get("poses", ""), "poses")
        if poses is not None and poses != cena["total_poses"]:
            imp.erro(num, "poses do resumo %s, contadas %s" % (poses, cena["total_poses"]))
        seg = _numero(imp, num, mapa.get("segundos", ""), "segundos")
        if seg is not None and not _conta_fecha(seg, cena["quadros"]):
            imp.erro(num, "segundos do resumo %s, contados %s" % (mapa.get("segundos"), _segundos(cena["quadros"])))
        risco = (mapa.get("risco_mao") or "").strip().lower()
        if risco != cena["risco_mao"]:
            imp.erro(num, "risco do resumo %s, calculado %s" % (risco or "(vazio)", cena["risco_mao"]))
    quadros = sum(c["quadros"] for c in cenas)
    poses = sum(c["total_poses"] for c in cenas)
    if "duracao_total_s" in campos:
        dur = _numero(imp, campos["duracao_total_s"][1], campos["duracao_total_s"][0], "duracao_total_s")
        if dur is not None and not _conta_fecha(dur, quadros):
            imp.erro(
                campos["duracao_total_s"][1],
                "duracao_total_s escrito %s, contado %s (%s quadros)"
                % (campos["duracao_total_s"][0], _segundos(quadros), quadros),
            )
    if "total_poses" in campos:
        declarado = _inteiro(imp, campos["total_poses"][1], campos["total_poses"][0], "total_poses")
        if declarado is not None and declarado != poses:
            imp.erro(
                campos["total_poses"][1],
                "total_poses do fecho %s, contado %s" % (declarado, poses),
            )
    return {
        "linhas": [{"cena": m.get("cena"), "titulo": m.get("titulo")} for _, m in tabela],
    }, i
