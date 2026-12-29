# -*- coding: utf-8 -*-
"""Matting em CPU com o ISNet general-use. Nao ocupa a placa."""
import os

import numpy as np
from PIL import Image, ImageFilter

CAMINHO_PADRAO = r"E:\PapelVivo\ferramentas\matting\isnet-general-use.onnx"
_SESSAO = None


def _sessao():
    global _SESSAO
    if _SESSAO is None:
        import onnxruntime as ort
        caminho = os.environ.get("PAPELVIVO_MATTING") or CAMINHO_PADRAO
        _SESSAO = ort.InferenceSession(caminho, providers=["CPUExecutionProvider"])
    return _SESSAO


def _entrada_nome():
    return _sessao().get_inputs()[0].name


def _letterbox(imagem, lado=1024):
    im = imagem.convert("RGB")
    w, h = im.size
    escala = float(lado) / float(max(w, h))
    nw = max(1, int(round(w * escala)))
    nh = max(1, int(round(h * escala)))
    redim = im.resize((nw, nh), Image.Resampling.LANCZOS)
    tela = Image.new("RGB", (lado, lado), (0, 0, 0))
    ox = (lado - nw) // 2
    oy = (lado - nh) // 2
    tela.paste(redim, (ox, oy))
    return tela, ox, oy, nw, nh


def _normalizar(tela):
    arr = np.asarray(tela).astype(np.float32) / 255.0
    arr = (arr - 0.5) / 1.0
    return np.transpose(arr, (2, 0, 1))[None, ...]


def _principal(saidas):
    melhor = None
    area = -1
    for saida in saidas:
        a = np.asarray(saida)
        if a.ndim < 2:
            continue
        esp = int(np.prod(a.shape[-2:]))
        if esp > area:
            area = esp
            melhor = a
    if melhor is None:
        raise RuntimeError("o matting nao devolveu mapa")
    while melhor.ndim > 2:
        melhor = melhor[0]
    return melhor.astype(np.float32)


def _minmax(mapa):
    lo = float(np.min(mapa))
    hi = float(np.max(mapa))
    if hi - lo < 1e-6:
        return np.zeros_like(mapa, dtype=np.float32)
    return (mapa - lo) / (hi - lo)


def _orientar(matte):
    """Pessoa no centro, cenario na borda. Se vier invertido, vira."""
    h, w = matte.shape
    mh = max(1, h // 10)
    mw = max(1, w // 10)
    canto = float(matte[:mh, :mw].mean())
    centro = float(matte[h // 3:2 * h // 3, w // 3:2 * w // 3].mean())
    if canto > centro + 0.05:
        return 1.0 - matte
    return matte


def matte(imagem):
    """Float32 H×W em 0..1. Claro e o recorte; escuro e o fundo."""
    im = imagem.convert("RGB")
    w, h = im.size
    tela, ox, oy, nw, nh = _letterbox(im, 1024)
    blob = _normalizar(tela)
    saidas = _sessao().run(None, {_entrada_nome(): blob})
    mapa = _minmax(_principal(saidas))
    mi = Image.fromarray(np.clip(np.rint(mapa * 255.0), 0, 255).astype(np.uint8), "L")
    mi = mi.crop((ox, oy, ox + nw, oy + nh))
    mi = mi.resize((w, h), Image.Resampling.BILINEAR)
    arr = np.asarray(mi).astype(np.float32) / 255.0
    return _orientar(arr)


def bbox_mascara(binaria):
    ys, xs = np.nonzero(binaria)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def rotular(binaria):
    """Componentes 4-conexos. Devolve rotulos int32, 0 e o fundo."""
    h, w = binaria.shape
    rot = np.zeros((h, w), dtype=np.int32)
    atual = 0
    for y in range(h):
        for x in range(w):
            if not binaria[y, x] or rot[y, x]:
                continue
            atual += 1
            pilha = [(y, x)]
            rot[y, x] = atual
            while pilha:
                cy, cx = pilha.pop()
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if ny < 0 or nx < 0 or ny >= h or nx >= w:
                        continue
                    if not binaria[ny, nx] or rot[ny, nx]:
                        continue
                    rot[ny, nx] = atual
                    pilha.append((ny, nx))
    return rot


def _rotulo_perto(rot, x, y, raio):
    h, w = rot.shape
    x = int(x)
    y = int(y)
    if 0 <= x < w and 0 <= y < h and rot[y, x]:
        return int(rot[y, x])
    melhor = None
    dist = None
    y0 = max(0, y - raio)
    y1 = min(h, y + raio + 1)
    x0 = max(0, x - raio)
    x1 = min(w, x + raio + 1)
    janela = rot[y0:y1, x0:x1]
    ys, xs = np.nonzero(janela)
    if len(xs) == 0:
        return None
    for yy, xx in zip(ys, xs):
        d = (int(yy) - (y - y0)) ** 2 + (int(xx) - (x - x0)) ** 2
        if dist is None or d < dist:
            dist = d
            melhor = int(janela[int(yy), int(xx)])
    return melhor


def mascara_do_corpo(binaria, x_pescoco, y_pescoco, passo=4):
    """O componente que cai no pescoco, de volta na resolucao cheia."""
    if binaria is None or not np.any(binaria):
        return None
    pequena = binaria[::passo, ::passo]
    if pequena.size == 0 or not np.any(pequena):
        return None
    rot = rotular(pequena)
    sx = int(x_pescoco) // passo
    sy = int(y_pescoco) // passo
    rotulo = _rotulo_perto(rot, sx, sy, raio=max(8, 48 // passo))
    if not rotulo:
        return None
    pequena_m = rot == rotulo
    cheia = np.repeat(np.repeat(pequena_m, passo, axis=0), passo, axis=1)
    cheia = cheia[:binaria.shape[0], :binaria.shape[1]]
    if cheia.shape[1] < binaria.shape[1] or cheia.shape[0] < binaria.shape[0]:
        tela = np.zeros_like(binaria, dtype=bool)
        tela[:cheia.shape[0], :cheia.shape[1]] = cheia
        cheia = tela
    return cheia


def componentes(binaria, passo=4, area_minima=1500):
    """Caixas (x0, y0, x1, y1, area) dos componentes grandes."""
    if not np.any(binaria):
        return []
    pequena = binaria[::passo, ::passo]
    rot = rotular(pequena)
    total = int(rot.max()) if rot.size else 0
    saida = []
    for r in range(1, total + 1):
        ys, xs = np.nonzero(rot == r)
        if len(xs) == 0:
            continue
        area = int(len(xs) * passo * passo)
        if area < area_minima:
            continue
        x0 = int(xs.min()) * passo
        y0 = int(ys.min()) * passo
        x1 = min(binaria.shape[1], (int(xs.max()) + 1) * passo)
        y1 = min(binaria.shape[0], (int(ys.max()) + 1) * passo)
        saida.append((x0, y0, x1, y1, area))
    saida.sort(key=lambda c: c[4], reverse=True)
    return saida


def _dilatar_bool(binaria, raio):
    if raio <= 0 or not np.any(binaria):
        return np.array(binaria, dtype=bool)
    im = Image.fromarray(np.array(binaria, dtype=np.uint8) * 255, "L")
    im = im.filter(ImageFilter.MaxFilter(int(raio) * 2 + 1))
    return np.array(im) > 0


def mascara_grande(binaria, passo=4, area_minima=1200):
    """Fica so com os componentes acima da area. O ruido some."""
    if binaria is None or not np.any(binaria):
        return np.zeros_like(binaria, dtype=bool) if binaria is not None else None
    pequena = binaria[::passo, ::passo]
    if not np.any(pequena):
        return np.zeros_like(binaria, dtype=bool)
    rot = rotular(pequena)
    manter = np.zeros(pequena.shape, dtype=bool)
    for r in range(1, int(rot.max()) + 1):
        area = int(np.count_nonzero(rot == r)) * passo * passo
        if area >= area_minima:
            manter |= rot == r
    cheia = np.repeat(np.repeat(manter, passo, axis=0), passo, axis=1)
    tela = np.zeros(binaria.shape, dtype=bool)
    tela[:min(cheia.shape[0], tela.shape[0]), :min(cheia.shape[1], tela.shape[1])] = (
        cheia[:tela.shape[0], :tela.shape[1]]
    )
    return tela


def _fechar_bool(binaria, raio):
    """Fecha furos menores que o raio. A borda externa quase nao anda."""
    if binaria is None or raio <= 0 or not np.any(binaria):
        return np.array(binaria, dtype=bool) if binaria is not None else None
    k = int(raio) * 2 + 1
    im = Image.fromarray(np.array(binaria, dtype=np.uint8) * 255, "L")
    im = im.filter(ImageFilter.MaxFilter(k))
    im = im.filter(ImageFilter.MinFilter(k))
    return np.array(im) > 0


def _sementes_claras(hsv, ocupado, chao, vmin, smax, area_minima):
    """Pixels claros e pouco saturados, no chao, fora do que ja foi marcado.

    O ceu entra no recorte do matting como fundo. Nao e semente.
    """
    H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    fora = chao & ~_dilatar_bool(ocupado, 6)
    semente = fora & (V >= vmin) & (S <= smax) & (H >= 8) & (H <= 50)
    grande = mascara_grande(semente, passo=2, area_minima=area_minima)
    if grande is None:
        return np.zeros(chao.shape, dtype=bool)
    return grande


def _recorte_desde_semente(imagem, semente, chao, caixa, pad_frac, pad_min, pad_max):
    """Cresce a semente so por dentro do matting do recorte. O morro nao entra."""
    h, w = semente.shape
    x0, y0, x1, y1 = caixa
    bw = max(1, x1 - x0)
    bh = max(1, y1 - y0)
    if max(bw, bh) > int(0.72 * max(h, w)):
        return None
    pad = min(int(pad_max), max(int(pad_min), int(pad_frac * max(bw, bh))))
    cx0 = max(0, x0 - pad)
    cy0 = max(0, y0 - pad)
    cx1 = min(w, x1 + pad)
    cy1 = min(h, y1 + pad)
    if cx1 - cx0 < 32 or cy1 - cy0 < 32:
        return None
    crop = imagem.crop((cx0, cy0, cx1, cy1))
    mt = matte(crop)
    animal = mt >= 0.18
    sem = semente[cy0:cy1, cx0:cx1]
    atual = sem & animal
    if int(atual.sum()) < 40:
        return None
    for _ in range(28):
        nxt = _dilatar_bool(atual, 3) & animal
        if int((nxt & ~atual).sum()) < 40:
            atual = nxt
            break
        atual = nxt
    fracao = float(atual.mean())
    if not (0.015 <= fracao <= 0.62):
        return None
    lados = (
        float(atual[:4].mean()),
        float(atual[-4:].mean()),
        float(atual[:, :4].mean()),
        float(atual[:, -4:].mean()),
    )
    if sum(1 for lado in lados if lado > 0.28) > 2:
        return None
    atual = _dilatar_bool(atual, 5) & (mt >= 0.10)
    atual &= chao[cy0:cy1, cx0:cx1]
    return cx0, cy0, cx1, cy1, atual, fracao


def _p90(valores):
    if valores is None or valores.size == 0:
        return 0.0
    return float(np.percentile(valores, 90))


def _brilho_de_la(hsv, mascara):
    """Lã clara chega perto do branco. Morro e folha pintados ficam abaixo."""
    if mascara is None or not np.any(mascara):
        return 0.0
    return _p90(hsv[:, :, 2][mascara])


def _completa_caixa(hsv, semente, pessoa, caixa):
    """Quando o recorte nao ve a figura, a caixa da lã clara ainda cobre o corpo.

    Cresce pouco para cima, onde esta o morro, e mais para os lados e para baixo.
    """
    h, w = semente.shape
    x0, y0, x1, y1 = [int(v) for v in caixa]
    bw = max(1, x1 - x0)
    bh = max(1, y1 - y0)
    n = int(semente[y0:y1, x0:x1].sum())
    if n < 2000 or n > 20000 or max(bw, bh) > 280 or bh < 100:
        return None
    if max(bw, bh) / float(min(bw, bh)) > 2.4:
        return None
    if n / float(bw * bh) < 0.25:
        return None
    sementes = np.zeros_like(semente, dtype=bool)
    sementes[y0:y1, x0:x1] = semente[y0:y1, x0:x1]
    if _brilho_de_la(hsv, sementes) < 248:
        return None
    ex0 = max(0, x0 - 28)
    ey0 = max(0, y0 - 12)
    ex1 = min(w, x1 + 110)
    ey1 = min(h, y1 + 64)
    miolo = np.zeros_like(semente, dtype=bool)
    miolo[ey0:ey1, ex0:ex1] = True
    miolo &= ~np.asarray(pessoa, dtype=bool)
    if int(miolo.sum()) < 800:
        return None
    return miolo


def _crescer_sementes(imagem, semente, chao, acum, hsv, pessoa, semente_minima, dilatacao, pad_frac, pad_min, pad_max, limite, completar=False):
    if semente is None or not np.any(semente):
        return 0
    grupo = _dilatar_bool(semente, dilatacao)
    comps = componentes(grupo, passo=2, area_minima=700)
    ordem = []
    for caixa in comps:
        n = int(semente[caixa[1]:caixa[3], caixa[0]:caixa[2]].sum())
        if n >= semente_minima:
            ordem.append((n, caixa))
    ordem.sort(key=lambda item: item[0], reverse=True)
    aceitos = 0
    for n, caixa in ordem[:limite]:
        achado = _recorte_desde_semente(
            imagem, semente, chao, caixa[:4], pad_frac, pad_min, pad_max,
        )
        if achado is not None:
            cx0, cy0, cx1, cy1, atual, fracao = achado
            brilho = _brilho_de_la(hsv[cy0:cy1, cx0:cx1], atual)
            if brilho < 242:
                print(
                    "VULTO rejeitado caixa=%s brilho=%.0f" % ((caixa[0], caixa[1], caixa[2], caixa[3]), brilho),
                    flush=True,
                )
                continue
            acum[cy0:cy1, cx0:cx1] |= atual
            aceitos += 1
            print(
                "VULTO sementes=%d caixa=%s fracao=%.3f" % (n, (caixa[0], caixa[1], caixa[2], caixa[3]), fracao),
                flush=True,
            )
            continue
        if not completar:
            continue
        miolo = _completa_caixa(hsv, semente, pessoa, caixa[:4])
        if miolo is None:
            continue
        acum |= miolo
        aceitos += 1
        print(
            "VULTO caixa sementes=%d caixa=%s" % (n, (caixa[0], caixa[1], caixa[2], caixa[3])),
            flush=True,
        )
    return aceitos


def completar_vultos(imagem, pessoa):
    """Figuras claras que o matting do quadro inteiro deixa de fora.

    A primeira passada fica no vulto maior. O que sobra de claro no chao,
    abaixo do ceu, vira um recorte proprio. Sem semente clara, nao ha figura.
    """
    base = imagem.convert("RGB")
    hsv = np.array(base.convert("HSV")).astype(np.int16)
    h, w = hsv.shape[:2]
    chao = np.zeros((h, w), dtype=bool)
    chao[int(h * 0.26):] = True
    pessoa = np.asarray(pessoa, dtype=bool)
    if pessoa.shape != (h, w):
        raise RuntimeError("mascara e imagem com tamanhos diferentes")
    acum = np.zeros((h, w), dtype=bool)
    estrita = _sementes_claras(hsv, pessoa, chao, 198, 158, 160)
    _crescer_sementes(
        base, estrita, chao, acum, hsv, pessoa,
        semente_minima=300, dilatacao=12, pad_frac=0.55, pad_min=36, pad_max=150, limite=10,
    )
    ocupado = pessoa | acum
    descoberta = estrita & ~_dilatar_bool(ocupado, 4)
    frouxa = _sementes_claras(hsv, _dilatar_bool(ocupado, 2), chao, 172, 182, 120)
    sobra = descoberta | frouxa
    _crescer_sementes(
        base, sobra, chao, acum, hsv, pessoa,
        semente_minima=180, dilatacao=8, pad_frac=0.40, pad_min=24, pad_max=80, limite=8,
        completar=True,
    )
    return acum


def tapar(imagem, binaria, raio=24):
    """Apaga o que ja foi marcado, para o matting achar o proximo personagem.

    O desenho final nao usa esta imagem. Ela so esconde o recorte ja achado.
    """
    arr = np.array(imagem.convert("RGB"))
    zona = _dilatar_bool(binaria, 10)
    anel = zona & ~np.asarray(binaria, dtype=bool)
    out = arr.copy()
    if np.any(anel):
        cor = np.median(arr[anel], axis=0)
        out[binaria] = cor.astype(np.uint8)
    else:
        out[binaria] = arr[binaria]
    borrado = np.array(Image.fromarray(out, "RGB").filter(ImageFilter.GaussianBlur(radius=float(raio))))
    out[zona] = borrado[zona]
    return Image.fromarray(out, "RGB")


def personagens(imagem, rodadas=5, area_minima=1200):
    """O vulto maior, mais as figuras claras que essa passada deixa no chao.

    `rodadas` fica na assinatura para quem ja chamava a busca repetida.
    A segunda figura nao aparece escondendo a primeira: o quadro inteiro
    devolve quase nada depois do maior. O complemento usa o recorte.
    """
    del rodadas
    base = imagem.convert("RGB")
    bruto = matte(base)
    limiar, fracao = escolher_limiar(bruto)
    pessoa = mascara_grande(bruto >= limiar, area_minima=area_minima)
    if pessoa is None:
        pessoa = np.zeros((base.size[1], base.size[0]), dtype=bool)
    pessoa = _fechar_bool(pessoa, 14)
    vultos = completar_vultos(base, pessoa)
    acum = pessoa | vultos
    return acum, limiar, fracao, [float(pessoa.mean()), float(vultos.mean())]


def escolher_limiar(matte_arr):
    """Limiar cuja area fica entre 1% e 45% da imagem. Cenario inteiro nao entra."""
    for limiar in (0.45, 0.55, 0.70, 0.35, 0.25):
        fracao = float((matte_arr >= limiar).mean())
        if 0.01 <= fracao <= 0.45:
            return limiar, fracao
    fracao = float((matte_arr >= 0.45).mean())
    return 0.45, fracao
