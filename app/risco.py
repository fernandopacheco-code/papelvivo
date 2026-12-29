# -*- coding: utf-8 -*-
"""Verificador de risco de comando (contencao de artefato).

O LTX-Video (img2video) deforma o que precisa inventar em movimento:
bracos levantados, maos grandes/perto da camera, corrida, pulos,
abracos e multidoes se movendo juntas sao a receita dos artefatos que
o Fernando rejeitou (a mao do aceno amplo da cena 01 da Ovelha virou
um borrao marrom na geracao real). Este modulo le o comando da cena
(movimento em portugues + prompt em ingles) e aponta os termos de
risco ANTES de gastar uma geracao.

E so um aviso (advisory): nunca bloqueia nada. Quem decide e o
Fernando, com o achado e a sugestao de contencao na tela.
"""
import re
import unicodedata

# Cada regra: (padroes, nivel, motivo, sugestao, familia).
# Os padroes sao aplicados sobre o texto normalizado (minusculas,
# sem acentos), entao sao escritos sem acentos. A familia serve
# para nao repetir o mesmo aviso em dois niveis (ex.: o aceno
# amplo em nivel alto dispensa o aviso generico de aceno).
_REGRAS = [
    # ---- ALTO: o que ja provou deformar ----
    (
        [r"acen\w*\s+(de verdade|amplo|ampla|grande|largo|larga|forte)"],
        "alto",
        "Aceno amplo com o braco subindo e balancando: foi o que "
        "virou um borrao marrom na mao da cena 01 da Ovelha.",
        "Troque por um aceno curto e travado em 2 ou 3 poses secas, "
        "com a mao no maximo na altura do ombro.",
        "aceno",
    ),
    (
        [r"waves?\s+(his|her|the)?\s*(right\s+|left\s+)?arm",
         r"waving[^.;]{0,30}(arm|hand|up and down)",
         r"arm\s+(waves|waving|goes up|up and down)"],
        "alto",
        "Prompt pede o braco acenando para cima e para baixo: o "
        "motor deforma a mao e o braco nesse movimento.",
        "Use 'waves in three locked stepped poses' (aceno em poses "
        "travadas), sem subir o braco.",
    ),
    (
        [r"bracos?\s+(sobe|sobem|levant\w*|ergu\w*|para cima|acima)",
         r"levant\w*\s+(o\s+|os\s+)?bracos?",
         r"ergu\w*\s+(o\s+|os\s+)?bracos?",
         r"raises?\s+(his|her|the)\s+(right\s+|left\s+)?arms?",
         r"raising\s+(his|her|the)\s+arms?",
         r"arms?\s+(raised|lifted|up in the air)"],
        "alto",
        "Braco levantado/erguido e o movimento que mais deforma "
        "maos e bracos neste motor.",
        "Mantenha os bracos baixos ou no maximo na horizontal, em "
        "poses secas e travadas.",
    ),
    (
        [r"maos?\s+(perto|proxim\w*|em direcao|na frente)\s+(da\s+|a\s+)?camera",
         r"hand\s+(close to|toward|towards|reaching to)\s+the camera",
         r"close[- ]?up\s+(of|on|da|do)?\s*(the\s+)?(hand|hands|mao|maos)"],
        "alto",
        "Mao perto da camera cresce e deforma: o motor inventa "
        "dedos no primeiro plano.",
        "Afaste a mao da camera e mantenha o personagem em plano "
        "medio, com as maos pequenas no quadro.",
    ),
    (
        [r"\bcorr\w+", r"\brun(ning|s)?\b", r"\bcorrid\w*"],
        "alto",
        "Corrida pede pernas e bracos em ciclo continuo: o stop "
        "motion vira borrao e os membros trocam de lugar.",
        "Troque por passos curtos e secos, um pe de cada vez, em "
        "poses travadas.",
    ),
    (
        [r"\bpul\w+", r"\bjump\w*", r"\bsalt\w+\s+(de|no|para)"],
        "alto",
        "Pulo tira o personagem do chao e o motor deforma o corpo "
        "inteiro no ar.",
        "Mantenha os pes no chao: um passo marcado ou uma pose de "
        "alegria com os pes plantados.",
    ),
    (
        [r"abrac\w*\s+(amplo|ampla|grande|forte|apertado)",
         r"big\s+hug", r"hugs?\s+\w+\s+tightly", r"tight\s+hug"],
        "alto",
        "Abraco amplo mistura dois corpos e quatro bracos: o motor "
        "funde os personagens.",
        "Aproxime os personagens parados, ombro a ombro, sem "
        "cruzar os bracos.",
    ),
    (
        [r"\bdanc\w+", r"\bdancing\b", r"\bdances\b"],
        "alto",
        "Danca e movimento continuo do corpo inteiro: deforma "
        "tronco, bracos e pernas ao mesmo tempo.",
        "Use um balanco minimo e travado, em poses secas, ou "
        "mantenha o personagem parado.",
    ),
    # ---- MEDIO: merece conferencia antes de gerar ----
    (
        [r"\bacen\w*", r"\bwav(e|es|ing)\b"],
        "medio",
        "Aceno mencionado sem detalhe de contencao: se subir o "
        "braco, deforma a mao.",
        "Confirme que o aceno e curto, travado em poses secas e "
        "com a mao abaixo do ombro.",
        "aceno",
    ),
    (
        [r"multidao[^.;]{0,40}(mov\w*|and\w*|danc\w*|gesticul\w*|acen\w*)",
         r"crowd\s+(moves|moving|dancing|waving|cheering)",
         r"everyone\s+(moves|dances|waves)",
         r"todos\s+(se movem|dancam|acenam|gesticulam)"],
        "medio",
        "Multidao se movendo junta faz o motor fundir rostos e "
        "corpos do fundo.",
        "Deixe a multidao parada ou com um unico gesto coletivo "
        "curto e travado.",
    ),
    (
        [r"gestos?\s+(largos?|amplos?|grandes?)",
         r"(wide|broad|big)\s+(gestures?|movements?)",
         r"bracos?\s+abertos", r"arms\s+(spread|wide\s+open|outstretched)"],
        "medio",
        "Gestos largos e bracos abertos aumentam a area que o "
        "motor precisa inventar a cada quadro.",
        "Reduza o gesto: movimento curto, perto do corpo, em "
        "poses secas.",
    ),
    (
        [r"\bgir\w+\s+(o\s+)?corpo", r"\b spinning\b", r"\bturns?\s+around\b",
         r"\brotat\w+"],
        "medio",
        "Girar o corpo inteiro troca frente e costas no meio do "
        "movimento e deforma o personagem.",
        "Troque o giro por uma virada de cabeca ou um passo "
        "lateral travado.",
    ),
    (
        [r"(aparece|surge|entra em cena)\s+(um|uma|o|a)\s+\w+",
         r"(appears?|enters?|walks in)\s+(a|an|the)\s+\w+"],
        "medio",
        "O comando sugere um elemento novo entrando em cena: se "
        "ele nao esta na imagem original, o motor inventa e "
        "deforma (foi assim que surgiu uma ovelha estranha na "
        "cena 01).",
        "Confira se esse elemento ja esta desenhado na imagem da "
        "cena; se nao estiver, tire do comando.",
    ),
    (
        [r"\bdepressa\b", r"\brapido\s+demais\b",
         r"\bvery\s+fast\s+mov\w*"],
        "medio",
        "Movimento rapido demais vira borrao no stop motion de "
        "poucos quadros.",
        "Descreva o movimento como lento, curto e em poses secas.",
    ),
]

_NIVEL_NUM = {"baixo": 0, "medio": 1, "alto": 2}


def _normalizar(texto):
    texto = (texto or "").lower()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return texto


def analisar(movimento, prompt=None):
    """Analisa o comando da cena e devolve o nivel de risco.

    Retorna {"nivel": "alto"|"medio"|"baixo",
             "achados": [{"termo", "motivo", "sugestao"}, ...]}.
    Nunca levanta excecao e nunca bloqueia: e um aviso para quem
    vai animar decidir antes de gastar a geracao.
    """
    texto = _normalizar((movimento or "") + " \n " + (prompt or ""))
    achados = []
    nivel = "baixo"
    familias = {}  # familia -> maior nivel ja avisado
    for regra in _REGRAS:
        padroes, nv, motivo, sugestao = regra[:4]
        familia = regra[4] if len(regra) > 4 else None
        if familia and familias.get(familia, -1) >= _NIVEL_NUM[nv]:
            continue  # mesmo assunto ja avisado em nivel igual/maior
        for padrao in padroes:
            m = re.search(padrao, texto)
            if m:
                achados.append({
                    "termo": m.group(0).strip(),
                    "nivel": nv,
                    "motivo": motivo,
                    "sugestao": sugestao,
                })
                if _NIVEL_NUM[nv] > _NIVEL_NUM[nivel]:
                    nivel = nv
                if familia:
                    familias[familia] = _NIVEL_NUM[nv]
                break  # um achado por regra basta
    return {"nivel": nivel, "achados": achados}
