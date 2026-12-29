# -*- coding: utf-8 -*-
"""Grafos do passe A, do passe B e do prato. Nao importa o grafo de video.

O prato nao entra nestes grafos. A colagem e inteira, em colagem.py,
para a diferenca fora da mascara poder ser zero.
"""
import math

CKPT_SD15 = "DreamShaper_8_pruned.safetensors"
CKPT_SDPOSE = "sdpose_wholebody_fp16.safetensors"
CONTROLNET = "control_v11p_sd15_openpose_fp16.safetensors"
IPADAPTER = "ip-adapter-plus_sd15.safetensors"
CLIP_VISION = "CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors"

PASSOS = 20
CFG = 6.5
SAMPLER = "dpmpp_2m"
SCHEDULER = "karras"
CN_FORCA = 1.0
CN_INICIO = 0.0
CN_FIM = 0.70
IP_PESO = 0.70
NEGATIVO_PADRAO = "extra limbs, extra fingers, deformed hands, duplicate person, text, watermark, blurry"
NEGATIVO_PRATO = "person, human, animal, face, hands, limbs, text, watermark"
DENOISE_PROVA = (0.30, 0.35, 0.40, 0.45)
DENOISE_TETO = 0.45
SEMENTE_PROVA = 451002


def tamanho_trabalho(w, h, max_w=512, max_h=768):
    """Cabe em max_w×max_h, sem ampliar, lados multiplos de 8."""
    escala = min(float(max_w) / float(w), float(max_h) / float(h), 1.0)
    tw = max(64, int(math.floor(w * escala)) // 8 * 8)
    th = max(64, int(math.floor(h * escala)) // 8 * 8)
    tw = min(tw, int(max_w) // 8 * 8)
    th = min(th, int(max_h) // 8 * 8)
    return int(tw), int(th)


def grafo_passe_a(imagem, ckpt=CKPT_SDPOSE):
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "LoadImage", "inputs": {"image": imagem}},
        "3": {
            "class_type": "SDPoseKeypointExtractor",
            "inputs": {
                "model": ["1", 0],
                "vae": ["1", 2],
                "image": ["2", 0],
                "batch_size": 1,
            },
        },
        "4": {"class_type": "PreviewAny", "inputs": {"source": ["3", 0]}},
    }


def grafo_passe_b(recorte, esqueleto, mascara, mestre, positivo, negativo,
                  semente, denoise, prefixo, fim_controlnet=CN_FIM):
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CKPT_SD15}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": positivo, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negativo, "clip": ["1", 1]}},
        "4": {"class_type": "IPAdapterModelLoader", "inputs": {"ipadapter_file": IPADAPTER}},
        "5": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": CLIP_VISION}},
        "6": {"class_type": "LoadImage", "inputs": {"image": mestre}},
        "7": {
            "class_type": "IPAdapterAdvanced",
            "inputs": {
                "model": ["1", 0],
                "ipadapter": ["4", 0],
                "image": ["6", 0],
                "weight": IP_PESO,
                "weight_type": "linear",
                "combine_embeds": "concat",
                "start_at": 0.0,
                "end_at": 1.0,
                "embeds_scaling": "V only",
                "clip_vision": ["5", 0],
            },
        },
        "8": {
            "class_type": "DifferentialDiffusion",
            "inputs": {"model": ["7", 0], "strength": 1.0},
        },
        "9": {"class_type": "LoadImage", "inputs": {"image": recorte}},
        "10": {"class_type": "LoadImage", "inputs": {"image": esqueleto}},
        "11": {"class_type": "LoadImage", "inputs": {"image": mascara}},
        "12": {"class_type": "ImageToMask", "inputs": {"image": ["11", 0], "channel": "red"}},
        "13": {
            "class_type": "GrowMask",
            "inputs": {"mask": ["12", 0], "expand": 8, "tapered_corners": True},
        },
        "14": {
            "class_type": "FeatherMask",
            "inputs": {"mask": ["13", 0], "left": 8, "top": 8, "right": 8, "bottom": 8},
        },
        "15": {"class_type": "ControlNetLoader", "inputs": {"control_net_name": CONTROLNET}},
        "16": {
            "class_type": "ControlNetApplyAdvanced",
            "inputs": {
                "positive": ["2", 0],
                "negative": ["3", 0],
                "control_net": ["15", 0],
                "image": ["10", 0],
                "strength": CN_FORCA,
                "start_percent": CN_INICIO,
                "end_percent": float(fim_controlnet),
            },
        },
        "17": {"class_type": "VAEEncode", "inputs": {"pixels": ["9", 0], "vae": ["1", 2]}},
        "18": {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["17", 0], "mask": ["14", 0]}},
        "19": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["8", 0],
                "seed": int(semente),
                "steps": PASSOS,
                "cfg": CFG,
                "sampler_name": SAMPLER,
                "scheduler": SCHEDULER,
                "positive": ["16", 0],
                "negative": ["16", 1],
                "latent_image": ["18", 0],
                "denoise": float(denoise),
            },
        },
        "20": {"class_type": "VAEDecode", "inputs": {"samples": ["19", 0], "vae": ["1", 2]}},
        "21": {"class_type": "SaveImage", "inputs": {"images": ["20", 0], "filename_prefix": prefixo}},
    }


def grafo_prato(recorte, mascara, positivo, negativo, semente, prefixo, denoise=1.0, cfg=None):
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CKPT_SD15}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": positivo, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negativo, "clip": ["1", 1]}},
        "4": {"class_type": "LoadImage", "inputs": {"image": recorte}},
        "5": {"class_type": "LoadImage", "inputs": {"image": mascara}},
        "6": {"class_type": "ImageToMask", "inputs": {"image": ["5", 0], "channel": "red"}},
        "7": {
            "class_type": "GrowMask",
            "inputs": {"mask": ["6", 0], "expand": 8, "tapered_corners": True},
        },
        "8": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["8", 0], "mask": ["7", 0]}},
        "10": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "seed": int(semente),
                "steps": PASSOS,
                "cfg": CFG if cfg is None else float(cfg),
                "sampler_name": SAMPLER,
                "scheduler": SCHEDULER,
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["9", 0],
                "denoise": float(denoise),
            },
        },
        "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["1", 2]}},
        "12": {"class_type": "SaveImage", "inputs": {"images": ["11", 0], "filename_prefix": prefixo}},
    }


def nos_de(grafo):
    return [no["class_type"] for no in grafo.values()]
