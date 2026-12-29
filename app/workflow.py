# -*- coding: utf-8 -*-
"""Workflow do ComfyUI (formato API) para animar uma cena com LTX-Video.

Pontos INTOCAVEIS de identidade e formato:
  - strength do LTXVImgToVideo = 1.0 (trava o primeiro quadro e o rosto);
  - resolucao de geracao 576x1024, condicionamento a 25 fps;
  - receitas permitidas: 'rapida' (49 frames, 20 steps) e
    'completa' (97 frames, 30 steps).
"""
import copy

from . import estilos as estilos_mod

CHECKPOINT = "ltx-video-2b-v0.9.5.safetensors"
CLIP = "t5xxl_fp8_e4m3fn.safetensors"

ESTILO_BASE = estilos_mod.ESTILO_PAPERCRAFT_BASE
NEGATIVO = estilos_mod.ESTILO_PAPERCRAFT_NEG

_MODELO = {
    "44": {"class_type": "CheckpointLoaderSimple",
           "inputs": {"ckpt_name": CHECKPOINT}},
    "38": {"class_type": "CLIPLoader",
           "inputs": {"clip_name": CLIP, "type": "ltxv", "device": "default"}},
    "6": {"class_type": "CLIPTextEncode",
          "inputs": {"text": "", "clip": ["38", 0]}},
    "7": {"class_type": "CLIPTextEncode",
          "inputs": {"text": NEGATIVO, "clip": ["38", 0]}},
    "78": {"class_type": "LoadImage",
           "inputs": {"image": ""}},
    "77": {"class_type": "LTXVImgToVideo",
           "inputs": {"positive": ["6", 0], "negative": ["7", 0],
                      "vae": ["44", 2], "image": ["78", 0],
                      "width": 576, "height": 1024, "length": 49,
                      "batch_size": 1, "strength": 1.0}},
    "69": {"class_type": "LTXVConditioning",
           "inputs": {"positive": ["77", 0], "negative": ["77", 1],
                      "frame_rate": 25.0}},
    "73": {"class_type": "KSamplerSelect",
           "inputs": {"sampler_name": "euler"}},
    "71": {"class_type": "LTXVScheduler",
           "inputs": {"latent": ["77", 2], "steps": 20, "max_shift": 2.05,
                      "base_shift": 0.95, "stretch": True, "terminal": 0.1}},
    "72": {"class_type": "SamplerCustom",
           "inputs": {"model": ["44", 0], "positive": ["69", 0],
                      "negative": ["69", 1], "sampler": ["73", 0],
                      "sigmas": ["71", 0], "latent_image": ["77", 2],
                      "add_noise": True, "noise_seed": 20261228, "cfg": 3.0}},
    "8": {"class_type": "VAEDecodeTiled",
          "inputs": {"samples": ["72", 0], "vae": ["44", 2],
                      "tile_size": 512, "overlap": 64,
                      "temporal_size": 16, "temporal_overlap": 4}}, 
    "80": {"class_type": "CreateVideo",
           "inputs": {"images": ["8", 0], "fps": 25.0}},
    "81": {"class_type": "SaveVideo",
           "inputs": {"video": ["80", 0], "filename_prefix": "",
                      "format": "auto", "codec": "auto"}},
}


def prompt_completo(movimento_en, estilo=None):
    """Prompt positivo final: base do estilo + movimento especifico da cena."""
    base = (estilo or {}).get("prompt_base") or ESTILO_BASE
    return base + movimento_en.strip()


def montar(imagem, movimento_en, prefixo_saida, seed=20261228,
           estilo=None, receita="rapida"):
    """Monta o workflow (formato API) para uma cena.

    receita: 'rapida' (49 frames, 20 steps) ou 'completa' (97 frames, 30 steps).
    """
    est = estilo or estilos_mod.obter("papercraft-stopmotion")
    rec = estilos_mod.obter_receita(receita)
    wf = copy.deepcopy(_MODELO)
    wf["6"]["inputs"]["text"] = prompt_completo(movimento_en, est)
    wf["7"]["inputs"]["text"] = est.get("negativo") or NEGATIVO
    wf["78"]["inputs"]["image"] = imagem
    wf["77"]["inputs"]["width"] = int(est.get("width", 576))
    wf["77"]["inputs"]["height"] = int(est.get("height", 1024))
    wf["77"]["inputs"]["length"] = int(rec["frames"])
    wf["77"]["inputs"]["strength"] = float(est.get("strength", 1.0))
    wf["69"]["inputs"]["frame_rate"] = float(est.get("fps_cond", 25.0))
    wf["71"]["inputs"]["steps"] = int(rec["steps"])
    wf["72"]["inputs"]["cfg"] = float(est.get("cfg", 3.0))
    # Sobrescritas da receita (ex.: destilada fp8): checkpoint proprio,
    # CFG e taxas de quadros da receita valem mais que os do estilo.
    if rec.get("checkpoint"):
        wf["44"]["inputs"]["ckpt_name"] = rec["checkpoint"]
    if rec.get("cfg") is not None:
        wf["72"]["inputs"]["cfg"] = float(rec["cfg"])
    if rec.get("fps_cond") is not None:
        wf["69"]["inputs"]["frame_rate"] = float(rec["fps_cond"])
    if rec.get("fps_saida") is not None:
        wf["80"]["inputs"]["fps"] = float(rec["fps_saida"])
    wf["72"]["inputs"]["noise_seed"] = int(seed)
    wf["81"]["inputs"]["filename_prefix"] = prefixo_saida
    return wf


def conferir(wf, receita=None):
    """Rede de seguranca: garante os parametros intocaveis antes de enviar."""
    erros = []
    i2v = wf["77"]["inputs"]
    if float(i2v["strength"]) != 1.0:
        erros.append("strength diferente de 1.0")
    if (i2v["width"], i2v["height"]) != (576, 1024):
        erros.append("dimensoes fora do padrao 576x1024")
    if receita is not None:
        rec = estilos_mod.obter_receita(receita)
        if i2v["length"] != rec["frames"]:
            erros.append("frames (%s) diferente da receita %s (%s)"
                         % (i2v["length"], rec["id"], rec["frames"]))
        if wf["71"]["inputs"]["steps"] != rec["steps"]:
            erros.append("steps (%s) diferente da receita %s (%s)"
                         % (wf["71"]["inputs"]["steps"], rec["id"], rec["steps"]))
    else:
        if i2v["length"] not in (49, 97):
            erros.append("frames fora das receitas aprovadas (49 ou 97)")
        if wf["71"]["inputs"]["steps"] not in (20, 30):
            erros.append("steps fora das receitas aprovadas (20 ou 30)")
    esperado_ckpt = CHECKPOINT
    if receita is not None:
        rec = estilos_mod.obter_receita(receita)
        if rec.get("checkpoint"):
            esperado_ckpt = rec["checkpoint"]
    if wf["44"]["inputs"]["ckpt_name"] != esperado_ckpt:
        erros.append("checkpoint diferente do esperado (%s)" % esperado_ckpt)
    if wf["38"]["inputs"]["clip_name"] != CLIP:
        erros.append("encoder de texto diferente do t5xxl fp8")
    return erros
