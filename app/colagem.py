# -*- coding: utf-8 -*-
"""Colagem inteira em cima do prato.

O prato nao entra no VAE. Fora da mascara dilatada os pixels gravados
sao os do prato, sem arredondamento. A faixa do feather e a unica mistura.
"""
import numpy as np
from PIL import Image, ImageFilter


def _rgb(origem):
    if isinstance(origem, np.ndarray):
        arr = origem
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        return np.ascontiguousarray(arr[:, :, :3], dtype=np.uint8)
    if isinstance(origem, Image.Image):
        return np.array(origem.convert("RGB"), dtype=np.uint8)
    with Image.open(origem) as im:
        return np.array(im.convert("RGB"), dtype=np.uint8)


def _alfa01(origem, altura, largura):
    if isinstance(origem, np.ndarray):
        arr = origem
        if arr.dtype == np.bool_ or arr.dtype == bool:
            return arr.astype(np.float32)
        arr = arr.astype(np.float32)
        if arr.ndim == 3:
            arr = arr[:, :, 0]
        if float(np.nanmax(arr)) > 1.0:
            arr = arr / 255.0
        return np.clip(arr, 0.0, 1.0)
    if isinstance(origem, Image.Image):
        im = origem
    else:
        im = Image.open(origem)
    im = im.convert("L")
    if im.size != (largura, altura):
        im = im.resize((largura, altura), Image.Resampling.BILINEAR)
    return np.array(im).astype(np.float32) / 255.0


def _zona(mascara, altura, largura):
    if isinstance(mascara, np.ndarray) and mascara.dtype == bool:
        return mascara
    if isinstance(mascara, np.ndarray):
        arr = mascara
        if arr.ndim == 3:
            arr = arr[:, :, 0]
        return arr > 0
    if isinstance(mascara, Image.Image):
        im = mascara.convert("L")
    else:
        with Image.open(mascara) as aberto:
            im = aberto.convert("L")
    if im.size != (largura, altura):
        raise ValueError("mascara com tamanho diferente do prato")
    return np.array(im) > 0


def dilatar(binaria, raio):
    if raio <= 0:
        return np.array(binaria, dtype=bool)
    im = Image.fromarray(np.array(binaria, dtype=np.uint8) * 255, "L")
    k = int(raio) * 2 + 1
    im = im.filter(ImageFilter.MaxFilter(k))
    return np.array(im) > 0


def _borrar(alfa, raio):
    if raio <= 0:
        return alfa
    im = Image.fromarray(np.clip(np.rint(alfa * 255.0), 0, 255).astype(np.uint8), "L")
    im = im.filter(ImageFilter.GaussianBlur(radius=float(raio)))
    return np.array(im).astype(np.float32) / 255.0


def compor(prato, recorte, alfa, x, y, dilatacao=16):
    """Cola o recorte. Devolve (imagem RGB, zona dilatada bool).

    Onde a zona e falsa, o array resultante e o prato original, byte a byte.
    """
    base = _rgb(prato)
    rec = _rgb(recorte)
    h, w = base.shape[:2]
    a = _alfa01(alfa, rec.shape[0], rec.shape[1])
    if a.shape[:2] != rec.shape[:2]:
        raise ValueError("alfa e recorte com tamanhos diferentes")
    x = int(x)
    y = int(y)
    rh, rw = a.shape
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(w, x + rw)
    y1 = min(h, y + rh)
    out = base.copy()
    zona = np.zeros((h, w), dtype=bool)
    if x1 <= x0 or y1 <= y0:
        return Image.fromarray(out), zona
    sy, sx = y0 - y, x0 - x
    rec_c = rec[sy:sy + (y1 - y0), sx:sx + (x1 - x0)]
    a_c = a[sy:sy + (y1 - y0), sx:sx + (x1 - x0)]
    cheia = np.zeros((h, w), dtype=np.float32)
    cheia[y0:y1, x0:x1] = a_c
    zona = dilatar(cheia > 0.02, int(dilatacao))
    suave = _borrar(cheia, raio=min(6, max(0, int(dilatacao) // 2)))
    suave = suave * zona.astype(np.float32)
    if not zona.any():
        return Image.fromarray(out), zona
    personagem = base.astype(np.float32)
    personagem[y0:y1, x0:x1] = rec_c.astype(np.float32)
    mist = personagem * suave[..., None] + base.astype(np.float32) * (1.0 - suave[..., None])
    mist = np.clip(np.rint(mist), 0, 255).astype(np.uint8)
    out[zona] = mist[zona]
    return Image.fromarray(out), zona


def gravar_zona(zona, caminho):
    Image.fromarray(np.array(zona, dtype=np.uint8) * 255, "L").save(caminho, "PNG")


def teste_pixel(prato, pose, mascara):
    """Maximo do |diferenca| fora da mascara. Zero e o aceite."""
    a = _rgb(prato)
    b = _rgb(pose)
    if a.shape != b.shape:
        raise ValueError("prato e pose com tamanhos diferentes")
    zona = _zona(mascara, a.shape[0], a.shape[1])
    if zona.shape != a.shape[:2]:
        raise ValueError("mascara com tamanho diferente do prato")
    fora = ~zona
    if not np.any(fora):
        return 0
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    return int(diff[fora].max())


def lado_a_lado(antes, depois):
    a = antes.convert("RGB") if isinstance(antes, Image.Image) else Image.open(antes).convert("RGB")
    b = depois.convert("RGB") if isinstance(depois, Image.Image) else Image.open(depois).convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size, Image.Resampling.LANCZOS)
    tela = Image.new("RGB", (a.size[0] * 2, a.size[1]))
    tela.paste(a, (0, 0))
    tela.paste(b, (a.size[0], 0))
    return tela
