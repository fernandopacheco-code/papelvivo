# -*- coding: utf-8 -*-
"""Esqueleto da pose, sem GPU.

O SDPose devolve keypoints no formato OpenPose. Este modulo gira o
osso em torno da articulacao pai, pelo numero da linha, e conserva o
comprimento. O desenho usa as cores do DWPose: o ControlNet OpenPose
ignora um palito de outra paleta.

Angulo positivo e horario na imagem (Y para baixo).
"""
import math
import re

import numpy as np
from PIL import Image, ImageDraw

LIMIAR = 0.3

# Membros 0-indexados, na ordem do body_limbSeq do DWPose (1-indexado menos 1).
MEMBROS = (
    (1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7),
    (1, 8), (8, 9), (9, 10), (1, 11), (11, 12), (12, 13),
    (1, 0), (0, 14), (14, 16), (0, 15), (15, 17),
)
CORES = (
    (255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0),
    (85, 255, 0), (0, 255, 0), (0, 255, 85), (0, 255, 170), (0, 255, 255),
    (0, 170, 255), (0, 85, 255), (0, 0, 255), (85, 0, 255),
    (170, 0, 255), (255, 0, 255), (255, 0, 170), (255, 0, 85),
)
_CORPO_CONFIANCA = (1, 2, 5, 8, 11)
_CHAVES = (
    "pose_keypoints_2d",
    "foot_keypoints_2d",
    "face_keypoints_2d",
    "hand_right_keypoints_2d",
    "hand_left_keypoints_2d",
)
# pivot: ("ponto", indice) ou ("meio", a, b). corpo: indices do corpo que giram.
_OSSOS = {
    "cabeca.giro": {"pivot": ("ponto", 1), "corpo": (0, 14, 15, 16, 17), "face": True, "maos": ()},
    "cabeca.inclina": {"pivot": ("ponto", 1), "corpo": (0, 14, 15, 16, 17), "face": True, "maos": ()},
    "tronco.giro": {
        "pivot": ("meio", 8, 11),
        "corpo": (0, 1, 2, 3, 4, 5, 6, 7, 14, 15, 16, 17),
        "face": True,
        "maos": ("hand_right_keypoints_2d", "hand_left_keypoints_2d"),
    },
    "braco_dir.ombro": {"pivot": ("ponto", 2), "corpo": (3, 4), "face": False, "maos": ("hand_right_keypoints_2d",)},
    "braco_dir.cotovelo": {"pivot": ("ponto", 3), "corpo": (4,), "face": False, "maos": ("hand_right_keypoints_2d",)},
    "braco_esq.ombro": {"pivot": ("ponto", 5), "corpo": (6, 7), "face": False, "maos": ("hand_left_keypoints_2d",)},
    "braco_esq.cotovelo": {"pivot": ("ponto", 6), "corpo": (7,), "face": False, "maos": ("hand_left_keypoints_2d",)},
    "perna_dir.quadril": {"pivot": ("ponto", 8), "corpo": (9, 10), "face": False, "maos": ()},
    "perna_dir.joelho": {"pivot": ("ponto", 9), "corpo": (10,), "face": False, "maos": ()},
    "perna_esq.quadril": {"pivot": ("ponto", 11), "corpo": (12, 13), "face": False, "maos": ()},
    "perna_esq.joelho": {"pivot": ("ponto", 12), "corpo": (13,), "face": False, "maos": ()},
}
_GLOSS = {
    "cabeca.giro": "head turned",
    "cabeca.inclina": "head tilted",
    "tronco.giro": "torso turned",
    "braco_esq.ombro": "left upper arm rotated",
    "braco_esq.cotovelo": "left forearm rotated",
    "braco_dir.ombro": "right upper arm rotated",
    "braco_dir.cotovelo": "right forearm rotated",
    "perna_esq.quadril": "left thigh rotated",
    "perna_esq.joelho": "left knee rotated",
    "perna_dir.quadril": "right thigh rotated",
    "perna_dir.joelho": "right knee rotated",
}
_RE_GRAUS = re.compile(r"([+-]?\d+)\s*$")
DEDOS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12),
    (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20),
)


class EsqueletoSemConfianca(Exception):
    def __init__(self):
        super().__init__("esqueleto sem confiança")


def pontos(flat):
    if not flat:
        return np.zeros((0, 3), dtype=np.float64)
    arr = np.array(flat, dtype=np.float64).reshape(-1, 3)
    return arr


def gravar(arr):
    return np.asarray(arr, dtype=np.float64).reshape(-1).tolist()


def copiar_pessoa(pessoa):
    novo = {}
    for chave in _CHAVES:
        if chave in pessoa and pessoa[chave] is not None:
            novo[chave] = list(pessoa[chave])
    return novo


def confianca_corpo(pessoa):
    corpo = pontos(pessoa.get("pose_keypoints_2d"))
    if len(corpo) < 12:
        return 0.0
    return float(np.mean([corpo[i, 2] for i in _CORPO_CONFIANCA]))


def exigir_confianca(pessoa, limiar=LIMIAR):
    nota = confianca_corpo(pessoa)
    if nota < limiar:
        raise EsqueletoSemConfianca()
    return nota


def _girar_xy(x, y, ox, oy, graus):
    th = math.radians(graus)
    c = math.cos(th)
    s = math.sin(th)
    dx = x - ox
    dy = y - oy
    return ox + dx * c - dy * s, oy + dx * s + dy * c


def _girar_todos(flat, ox, oy, graus, limiar=LIMIAR):
    arr = pontos(flat)
    if len(arr) == 0:
        return list(flat or [])
    for i in range(len(arr)):
        if arr[i, 2] < limiar or arr[i, 0] < 0 or arr[i, 1] < 0:
            continue
        arr[i, 0], arr[i, 1] = _girar_xy(arr[i, 0], arr[i, 1], ox, oy, graus)
    return gravar(arr)


def _pivot(corpo, spec):
    tipo = spec[0]
    if tipo == "ponto":
        i = spec[1]
        if i >= len(corpo) or corpo[i, 2] < LIMIAR or corpo[i, 0] < 0:
            return None
        return float(corpo[i, 0]), float(corpo[i, 1])
    a, b = spec[1], spec[2]
    if a >= len(corpo) or b >= len(corpo):
        return None
    if corpo[a, 2] < LIMIAR or corpo[b, 2] < LIMIAR:
        return None
    return float((corpo[a, 0] + corpo[b, 0]) / 2.0), float((corpo[a, 1] + corpo[b, 1]) / 2.0)


def aplicar_deslocamento(pessoa, deslocamento):
    """Devolve uma pessoa nova. `igual` e uma copia. Junta desconhecida nao gira."""
    d = (deslocamento or "").replace("\u2212", "-").strip()
    if d == "" or d == "igual":
        return copiar_pessoa(pessoa)
    chave = d.split()[0]
    spec = _OSSOS.get(chave)
    if spec is None:
        return copiar_pessoa(pessoa)
    m = _RE_GRAUS.search(d)
    graus = int(m.group(1)) if m else 0
    if graus == 0:
        return copiar_pessoa(pessoa)
    corpo = pontos(pessoa.get("pose_keypoints_2d"))
    pivot = _pivot(corpo, spec["pivot"])
    if pivot is None:
        raise EsqueletoSemConfianca()
    ox, oy = pivot
    novo = copiar_pessoa(pessoa)
    corpo_n = pontos(novo.get("pose_keypoints_2d"))
    for i in spec["corpo"]:
        if i >= len(corpo_n):
            continue
        if corpo_n[i, 2] < LIMIAR or corpo_n[i, 0] < 0 or corpo_n[i, 1] < 0:
            continue
        corpo_n[i, 0], corpo_n[i, 1] = _girar_xy(corpo_n[i, 0], corpo_n[i, 1], ox, oy, graus)
    novo["pose_keypoints_2d"] = gravar(corpo_n)
    if spec.get("face"):
        novo["face_keypoints_2d"] = _girar_todos(novo.get("face_keypoints_2d"), ox, oy, graus)
    for mao in spec.get("maos") or ():
        novo[mao] = _girar_todos(novo.get(mao), ox, oy, graus)
    return novo


def graus_pedidos(deslocamento):
    d = (deslocamento or "").replace("\u2212", "-")
    m = _RE_GRAUS.search(d)
    return int(m.group(1)) if m else 0


def junta_de(deslocamento):
    d = (deslocamento or "").replace("\u2212", "-").strip()
    if not d or d == "igual":
        return ""
    return d.split()[0]


def frase_sampler(deslocamento):
    """Gloss curto em ingles. O esqueleto carrega o angulo; o texto nao inventa a historia."""
    return _GLOSS.get(junta_de(deslocamento), "")


def angulo_cabeca(pessoa):
    """0 = nariz acima do pescoco. Positivo = nariz para a direita (horario)."""
    corpo = pontos(pessoa.get("pose_keypoints_2d"))
    if len(corpo) < 2:
        return 0.0
    dx = float(corpo[0, 0] - corpo[1, 0])
    dy = float(corpo[0, 1] - corpo[1, 1])
    return math.degrees(math.atan2(dx, -dy))


def delta_angulo(antes, depois):
    d = (depois - antes + 180.0) % 360.0 - 180.0
    return float(d)


def gesto_apareceu(delta, pedido, minimo=2.0):
    if pedido > 0:
        return delta >= minimo
    if pedido < 0:
        return delta <= -minimo
    return False


def bbox_pontos(pessoa, limiar=LIMIAR):
    xs = []
    ys = []
    for chave in _CHAVES:
        arr = pontos(pessoa.get(chave))
        for x, y, s in arr:
            if s >= limiar and x >= 0 and y >= 0:
                xs.append(float(x))
                ys.append(float(y))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def caixa(silhueta, esqueleto_bb, largura, altura, folga=0.15):
    """Uniao, folga e lados multiplos de 8, dentro da imagem."""
    boxes = [b for b in (silhueta, esqueleto_bb) if b]
    if not boxes:
        raise RuntimeError("sem caixa de recorte")
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    bw = max(1.0, x1 - x0)
    bh = max(1.0, y1 - y0)
    x0 -= bw * folga
    y0 -= bh * folga
    x1 += bw * folga
    y1 += bh * folga
    x0 = max(0, int(math.floor(x0)))
    y0 = max(0, int(math.floor(y0)))
    x1 = min(int(largura), int(math.ceil(x1)))
    y1 = min(int(altura), int(math.ceil(y1)))
    x0 = (x0 // 8) * 8
    y0 = (y0 // 8) * 8
    w = x1 - x0
    h = y1 - y0
    w = min(int(largura) - x0, int(math.ceil(w / 8.0) * 8))
    h = min(int(altura) - y0, int(math.ceil(h / 8.0) * 8))
    w = (w // 8) * 8
    h = (h // 8) * 8
    if w < 64 or h < 64:
        raise RuntimeError("recorte pequeno demais")
    return int(x0), int(y0), int(w), int(h)


def projetar(pessoa, caixa_xywh, largura, altura):
    """Leva keypoints da imagem cheia para o recorte de trabalho."""
    x, y, w, h = caixa_xywh
    sx = float(largura) / float(w)
    sy = float(altura) / float(h)
    novo = copiar_pessoa(pessoa)
    for chave in _CHAVES:
        if chave not in novo:
            continue
        arr = pontos(novo[chave])
        if len(arr) == 0:
            continue
        validos = (arr[:, 2] > 0) & (arr[:, 0] >= 0) & (arr[:, 1] >= 0)
        arr[validos, 0] = (arr[validos, 0] - x) * sx
        arr[validos, 1] = (arr[validos, 1] - y) * sy
        novo[chave] = gravar(arr)
    return novo


def _desenhar_corpo(draw, corpo, limiar, espessura, raio):
    for i, (a, b) in enumerate(MEMBROS):
        if a >= len(corpo) or b >= len(corpo):
            continue
        if corpo[a, 2] < limiar or corpo[b, 2] < limiar:
            continue
        cor = CORES[i % len(CORES)]
        draw.line(
            [(float(corpo[a, 0]), float(corpo[a, 1])), (float(corpo[b, 0]), float(corpo[b, 1]))],
            fill=cor, width=int(espessura),
        )
    for i in range(min(18, len(corpo))):
        if corpo[i, 2] < limiar:
            continue
        x, y = float(corpo[i, 0]), float(corpo[i, 1])
        cor = CORES[i % len(CORES)]
        draw.ellipse((x - raio, y - raio, x + raio, y + raio), fill=cor)


def _desenhar_mao(draw, flat, limiar, espessura):
    arr = pontos(flat)
    if len(arr) < 21:
        return
    if float(arr[:, 2].mean()) < limiar:
        return
    for a, b in DEDOS:
        if arr[a, 2] < limiar or arr[b, 2] < limiar:
            continue
        draw.line(
            [(float(arr[a, 0]), float(arr[a, 1])), (float(arr[b, 0]), float(arr[b, 1]))],
            fill=(0, 0, 255), width=int(espessura),
        )


def desenhar(pessoa, largura, altura, limiar=LIMIAR, espessura=4):
    im = Image.new("RGB", (int(largura), int(altura)), (0, 0, 0))
    draw = ImageDraw.Draw(im)
    corpo = pontos(pessoa.get("pose_keypoints_2d"))
    raio = max(2, int(espessura))
    _desenhar_corpo(draw, corpo, limiar, espessura, raio)
    _desenhar_mao(draw, pessoa.get("hand_right_keypoints_2d"), limiar, max(2, espessura - 1))
    _desenhar_mao(draw, pessoa.get("hand_left_keypoints_2d"), limiar, max(2, espessura - 1))
    return im


def raster(pessoa, largura, altura, espessura=12, raio=16):
    """Mascara do palito novo, para o denoise alcancar o membro no lugar novo."""
    im = Image.new("L", (int(largura), int(altura)), 0)
    draw = ImageDraw.Draw(im)
    corpo = pontos(pessoa.get("pose_keypoints_2d"))
    for a, b in MEMBROS:
        if a >= len(corpo) or b >= len(corpo):
            continue
        if corpo[a, 2] < LIMIAR or corpo[b, 2] < LIMIAR:
            continue
        draw.line(
            [(float(corpo[a, 0]), float(corpo[a, 1])), (float(corpo[b, 0]), float(corpo[b, 1]))],
            fill=255, width=int(espessura),
        )
    for i in (0, 14, 15, 16, 17):
        if i >= len(corpo) or corpo[i, 2] < LIMIAR:
            continue
        x, y = float(corpo[i, 0]), float(corpo[i, 1])
        draw.ellipse((x - raio, y - raio, x + raio, y + raio), fill=255)
    return np.array(im) > 0
