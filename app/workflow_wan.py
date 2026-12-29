# -*- coding: utf-8 -*-
"""Workflow do ComfyUI (formato API) para animar uma cena com o
Wan 2.1 Fun 1.3B InP (Alibaba-PAI) usando SOMENTE nos nativos do core.

Decisao de arquitetura (troca de motor, 28/12/2026): caminho NATIVO,
sem o wrapper do kijai (ComfyUI-WanVideoWrapper). Motivos:
  - o ComfyUI core ja traz todos os nos necessarios (UNETLoader,
    CLIPLoader tipo 'wan', VAELoader, CLIPVisionLoader/CLIPVisionEncode,
    WanFirstLastFrameToVideo, ModelSamplingSD3, KSampler);
  - o wrapper depende de otimizacoes que NAO existem no ROCm/Windows
    (Triton, SageAttention) e cairia para atencao SDPA padrao, mais
    lenta e com mais risco de quebra nesta maquina;
  - menos pecas de terceiros = menos superficie de falha no PC do
    Fernando. O no oficial do template Fun InP (WanFunInpaintToVideo)
    e, no codigo-fonte do core, um atalho que chama exatamente o
    WanFirstLastFrameToVideo com o clip vision da imagem inicial --
    usar o no FLF direto e equivalente (comfy_extras/nodes_wan.py).

O Fun InP recebe DUAS imagens (quadro inicial e quadro final) e gera
a transicao entre elas: o Fernando posa os dois extremos e o modelo
interpola o meio, inventando muito menos mao pelo caminho.

Parametros = template oficial Comfy-Org de Wan2.1 Fun InP
(templates/wan2.1_fun_inp.json, docs.comfy.org/tutorials/video/wan/fun-inp):
  - KSampler: 20 passos, cfg 6, uni_pc, simple, denoise 1.0;
  - ModelSamplingSD3 shift 5.0 (o shift 8.0 e do FLF2V 14B, nao deste);
  - CreateVideo a 16 fps (fps nativo do Wan 2.1);
  - um unico CLIPVisionEncode, da imagem INICIAL (crop 'none'),
    ligado em clip_vision_start_image;
  - prompt negativo oficial do Wan (o do template, em chines), que
    mira justamente maos mal desenhadas e dedos fundidos.
Grade de trabalho: 480x832 (retrato 480p do 1.3B, multiplo de 16,
proporcao mais proxima do 576x1024 das cenas). O acabamento
(app/pos.py) recebe o bruto e faz o resto (fps=12 travado, upscale
1080x1920, textura de papel) sem mudanca.

Protecao da maquina: este grafo roda sob o mesmo lancamento do
ComfyUI com --cpu-vae usado pelo LTX (o flag e do processo, nao do
workflow) e o decode usa VAEDecodeTiled nos mesmos parametros
temporais do workflow LTX (temporal_size 16, temporal_overlap 4).
"""
import copy

from . import estilos as estilos_mod
from . import workflow as wf_ltx

MODELO = "wan2.1_fun_inp_1.3B_bf16.safetensors"
TEXTO = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
VAE = "wan_2.1_vae.safetensors"
VISAO = "clip_vision_h.safetensors"

# Prompt negativo oficial do template Comfy-Org do Wan2.1 Fun InP.
NEGATIVO_WAN = (
    "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，"
    "静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，"
    "多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，"
    "形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，"
    "背景人很多，倒着走"
)

_MODELO_GRAFO = {
    "37": {"class_type": "UNETLoader",
           "inputs": {"unet_name": MODELO, "weight_dtype": "default"}},
    "38": {"class_type": "CLIPLoader",
           "inputs": {"clip_name": TEXTO, "type": "wan",
                      "device": "default"}},
    "39": {"class_type": "VAELoader",
           "inputs": {"vae_name": VAE}},
    "49": {"class_type": "CLIPVisionLoader",
           "inputs": {"clip_name": VISAO}},
    "52": {"class_type": "LoadImage",
           "inputs": {"image": ""}},
    "72": {"class_type": "LoadImage",
           "inputs": {"image": ""}},
    "51": {"class_type": "CLIPVisionEncode",
           "inputs": {"clip_vision": ["49", 0], "image": ["52", 0],
                      "crop": "none"}},
    "6": {"class_type": "CLIPTextEncode",
          "inputs": {"text": "", "clip": ["38", 0]}},
    "7": {"class_type": "CLIPTextEncode",
          "inputs": {"text": NEGATIVO_WAN, "clip": ["38", 0]}},
    "76": {"class_type": "WanFirstLastFrameToVideo",
           "inputs": {"positive": ["6", 0], "negative": ["7", 0],
                      "vae": ["39", 0], "width": 480, "height": 832,
                      "length": 49, "batch_size": 1,
                      "clip_vision_start_image": ["51", 0],
                      "start_image": ["52", 0],
                      "end_image": ["72", 0]}},
    "67": {"class_type": "ModelSamplingSD3",
           "inputs": {"model": ["37", 0], "shift": 5.0}},
    "3": {"class_type": "KSampler",
          "inputs": {"model": ["67", 0], "positive": ["76", 0],
                     "negative": ["76", 1], "latent_image": ["76", 2],
                     "seed": 20261228, "steps": 20, "cfg": 6.0,
                     "sampler_name": "uni_pc", "scheduler": "simple",
                     "denoise": 1.0}},
    "8": {"class_type": "VAEDecodeTiled",
          "inputs": {"samples": ["3", 0], "vae": ["39", 0],
                      "tile_size": 512, "overlap": 64,
                      "temporal_size": 16, "temporal_overlap": 4}},
    "80": {"class_type": "CreateVideo",
           "inputs": {"images": ["8", 0], "fps": 16.0}},
    "81": {"class_type": "SaveVideo",
           "inputs": {"video": ["80", 0], "filename_prefix": "",
                      "format": "auto", "codec": "auto"}},
}


def montar(imagem, movimento_en, prefixo_saida, seed=20261228,
           estilo=None, receita="wan-13b", imagem_fim=None):
    """Monta o workflow Wan (formato API) para uma cena.

    imagem: nome da imagem inicial ja enviada ao ComfyUI.
    imagem_fim: nome da imagem final ja enviada; se None, usa a
    propria imagem inicial como quadro final (pose travada).
    """
    est = estilo or estilos_mod.obter("papercraft-stopmotion")
    rec = estilos_mod.obter_receita(receita)
    wf = copy.deepcopy(_MODELO_GRAFO)
    wf["6"]["inputs"]["text"] = wf_ltx.prompt_completo(movimento_en, est)
    wf["7"]["inputs"]["text"] = est.get("negativo_wan") or NEGATIVO_WAN
    wf["52"]["inputs"]["image"] = imagem
    wf["72"]["inputs"]["image"] = imagem_fim or imagem
    wf["76"]["inputs"]["width"] = int(rec.get("largura", 480))
    wf["76"]["inputs"]["height"] = int(rec.get("altura", 832))
    wf["76"]["inputs"]["length"] = int(rec["frames"])
    wf["67"]["inputs"]["shift"] = float(rec.get("shift", 5.0))
    wf["3"]["inputs"]["seed"] = int(seed)
    wf["3"]["inputs"]["steps"] = int(rec["steps"])
    wf["3"]["inputs"]["cfg"] = float(rec.get("cfg", 6.0))
    if rec.get("fps_saida") is not None:
        wf["80"]["inputs"]["fps"] = float(rec["fps_saida"])
    wf["81"]["inputs"]["filename_prefix"] = prefixo_saida
    return wf


def conferir(wf, receita=None):
    """Rede de seguranca: garante os parametros do motor Wan."""
    erros = []
    rec = estilos_mod.obter_receita(receita) if receita else None
    if wf["37"]["inputs"]["unet_name"] != MODELO:
        erros.append("modelo Wan diferente do esperado (%s)" % MODELO)
    if wf["38"]["inputs"]["clip_name"] != TEXTO:
        erros.append("encoder de texto diferente do umt5 fp8 scaled")
    if wf["38"]["inputs"]["type"] != "wan":
        erros.append("CLIPLoader fora do tipo 'wan'")
    if wf["39"]["inputs"]["vae_name"] != VAE:
        erros.append("VAE diferente do wan_2.1_vae")
    if wf["49"]["inputs"]["clip_name"] != VISAO:
        erros.append("CLIP Vision diferente do clip_vision_h")
    flf = wf["76"]["inputs"]
    if rec is not None:
        if (flf["width"], flf["height"]) != (int(rec.get("largura", 480)),
                                             int(rec.get("altura", 832))):
            erros.append("dimensoes fora da receita %s" % rec["id"])
        if flf["length"] != rec["frames"]:
            erros.append("frames (%s) diferente da receita %s (%s)"
                         % (flf["length"], rec["id"], rec["frames"]))
        if wf["3"]["inputs"]["steps"] != rec["steps"]:
            erros.append("steps (%s) diferente da receita %s (%s)"
                         % (wf["3"]["inputs"]["steps"], rec["id"],
                            rec["steps"]))
        if float(wf["3"]["inputs"]["cfg"]) != float(rec.get("cfg", 6.0)):
            erros.append("cfg diferente da receita %s" % rec["id"])
        if float(wf["67"]["inputs"]["shift"]) != float(rec.get("shift", 5.0)):
            erros.append("shift diferente da receita %s" % rec["id"])
    if wf["3"]["inputs"]["sampler_name"] != "uni_pc":
        erros.append("sampler diferente do uni_pc oficial")
    if wf["3"]["inputs"]["scheduler"] != "simple":
        erros.append("scheduler diferente do simple oficial")
    return erros
