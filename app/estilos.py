# -*- coding: utf-8 -*-
"""Catalogo aberto de estilos de animacao e receitas de geracao do PapelVivo.

O estilo 'papercraft-stopmotion' preserva integralmente os parametros
sagrados das historias biblicas (strength 1.0, 576x1024, acabamento
stop motion 12 poses/s -> 1080x1920). Novos estilos (como os de canais
dark) convivem no mesmo motor sem alterar uma linha do fluxo principal.
Estilos customizados adicionais podem ser colocados em dados/estilos/*.json.
"""
import copy
import glob
import json
import os

RECEITAS = {
    "wan-13b": {
        "id": "wan-13b",
        "nome": "Wan 2.1 1.3B (49q · 20p · 16 fps)",
        "motor": "wan",
        "frames": 49,
        "steps": 20,
        "duracao_aprox_s": 3.1,
        "descricao": ("Motor Wan 2.1 Fun 1.3B InP (quadro inicial e final): "
                      "49 quadros a 16 fps (a cena fica com ~3,1 s), "
                      "20 passos, cfg 6, shift 5"),
        "cfg": 6.0,
        "shift": 5.0,
        "largura": 480,
        "altura": 832,
        "fps_bruto": 16,
        "fps_saida": 16,
    },
    "rapida": {
        "id": "rapida",
        "nome": "Stopmotion 4s (49q · 20p · 12 fps)",
        "frames": 49,
        "steps": 20,
        "duracao_aprox_s": 4.1,
        "descricao": "49 quadros a 12 fps (a cena fica com ~4 s), 20 passos",
        "fps_cond": 12.0,
        "fps_saida": 12,
    },
    "destilada": {
        "id": "destilada",
        "nome": "Destilado rápido (49q · 8p · fp8)",
        "frames": 49,
        "steps": 8,
        "duracao_aprox_s": 4.1,
        "descricao": "Modelo destilado fp8: 8 passos, CFG 1, 49 quadros a 12 fps (a cena fica com ~4 s)",
        "checkpoint": "ltxv-2b-0.9.8-distilled-fp8.safetensors",
        "cfg": 1.0,
        "fps_cond": 12.0,
        "fps_saida": 12,
    },
    "completa": {
        "id": "completa",
        "nome": "Longa (97q · 30p)",
        "frames": 97,
        "steps": 30,
        "duracao_aprox_s": 3.9,
        "descricao": "97 quadros, 30 passos (~50-65 min/cena na RX 7600)",
    },
}

ESTILO_PAPERCRAFT_BASE = (
    "Handcrafted stop-motion papercraft scene with sculpted paper characters "
    "in a layered paper world, visible sculpted paper texture, folded edges "
    "and layered cardboard everywhere, like a handmade paper diorama filmed "
    "frame by frame. The characters move in clear, stepped stop-motion poses. "
    "Locked-off static camera, absolutely no camera movement, no zoom, no pan. "
    "Sharp and detailed paper background, warm daylight, charming handmade feel. "
    "In this scene: "
)

ESTILO_PAPERCRAFT_NEG = (
    "low quality, worst quality, deformed, distorted, disfigured, motion smear, "
    "motion artifacts, fused fingers, bad anatomy, weird hand, ugly, smooth fluid "
    "motion, morphing, melting paper, warping, face changing, different person, "
    "identity drift, extra fingers, missing fingers, camera movement, zoom, pan, "
    "blur, photorealistic, cgi game render"
)

ESTILOS_EMBUTIDOS = {
    "papercraft-stopmotion": {
        "id": "papercraft-stopmotion",
        "nome": "Papercraft Stop Motion",
        "badge": "Stop Motion",
        "descricao": "Padrao sagrado: 12 poses/s, textura de papel e camera travada.",
        "sagrado": True,
        "receita_padrao": "wan-13b",
        "prompt_base": ESTILO_PAPERCRAFT_BASE,
        "negativo": ESTILO_PAPERCRAFT_NEG,
        "strength": 1.0,
        "width": 576,
        "height": 1024,
        "cfg": 3.0,
        "fps_cond": 25.0,
        "filtro_pos": (
            "fps=12,scale=1080:1920:flags=lanczos,"
            "noise=alls=6:allf=t+u,fps=24,format=yuv420p"
        ),
        "crf": 17,
    },
    "dark-cinematic": {
        "id": "dark-cinematic",
        "nome": "Dark Cinematic",
        "badge": "Dark Cinema",
        "descricao": "Canais dark: movimento fluido 24fps, contraste dramatico e atmosfera densa.",
        "sagrado": False,
        "prompt_base": (
            "Atmospheric dark cinematic scene with deep shadows, subtle volumetric "
            "dust and dramatic moody lighting, faithful character silhouette and "
            "face locked to the original frame, controlled slow tension. In this scene: "
        ),
        "negativo": (
            "low quality, worst quality, deformed, distorted, disfigured, face changing, "
            "identity drift, warping, melting, bright cheerful cartoon, oversaturated, "
            "extra fingers, fused limbs, watermark, text, blurry"
        ),
        "strength": 1.0,
        "width": 576,
        "height": 1024,
        "cfg": 3.0,
        "fps_cond": 25.0,
        "filtro_pos": (
            "scale=1080:1920:flags=lanczos,"
            "eq=contrast=1.06:brightness=-0.02,"
            "noise=alls=3:allf=t,fps=24,format=yuv420p"
        ),
        "crf": 17,
    },
    "dark-ink-noir": {
        "id": "dark-ink-noir",
        "nome": "Dark Noir / Gravura",
        "badge": "Dark Noir",
        "descricao": "Canais dark: cadencia estilizada 18fps, alto contraste e grao de filme.",
        "sagrado": False,
        "prompt_base": (
            "Dramatic chiaroscuro graphic novel illustration come to life, stark ink "
            "shadows, crisp edges, brooding atmosphere, locked character identity. "
            "In this scene: "
        ),
        "negativo": (
            "low quality, worst quality, deformed, face changing, identity drift, "
            "warping, neon colors, cheerful daylight, plastic 3d, watermark, text"
        ),
        "strength": 1.0,
        "width": 576,
        "height": 1024,
        "cfg": 3.0,
        "fps_cond": 25.0,
        "filtro_pos": (
            "fps=18,scale=1080:1920:flags=lanczos,"
            "eq=contrast=1.10:saturation=0.85,"
            "noise=alls=4:allf=t,fps=24,format=yuv420p"
        ),
        "crf": 17,
    },
    "fluido-24fps": {
        "id": "fluido-24fps",
        "nome": "Fluido 24fps",
        "badge": "Fluido 24p",
        "descricao": "Preserva fielmente a arte original com movimento continuo sem stop motion.",
        "sagrado": False,
        "prompt_base": (
            "Faithful animation of the original artwork, natural coherent motion, "
            "locked character face and details, clean lighting and crisp background. "
            "In this scene: "
        ),
        "negativo": (
            "low quality, worst quality, deformed, distorted, face changing, "
            "identity drift, warping, morphing, extra fingers, watermark, text"
        ),
        "strength": 1.0,
        "width": 576,
        "height": 1024,
        "cfg": 3.0,
        "fps_cond": 25.0,
        "filtro_pos": (
            "scale=1080:1920:flags=lanczos,fps=24,format=yuv420p"
        ),
        "crf": 17,
    },
}


def listar(estilos_dir=None):
    """Retorna todos os estilos disponiveis (embutidos + dados/estilos/*.json)."""
    catalogo = copy.deepcopy(ESTILOS_EMBUTIDOS)
    if estilos_dir and os.path.isdir(estilos_dir):
        for arq in sorted(glob.glob(os.path.join(estilos_dir, "*.json"))):
            try:
                with open(arq, encoding="utf-8") as f:
                    custom = json.load(f)
                eid = custom.get("id") or os.path.splitext(os.path.basename(arq))[0]
                if eid == "papercraft-stopmotion":
                    continue  # nunca sobrescreve o estilo sagrado
                base = copy.deepcopy(ESTILOS_EMBUTIDOS["fluido-24fps"])
                base.update(custom)
                base["id"] = eid
                base["sagrado"] = False
                catalogo[eid] = base
            except Exception:
                continue
    return list(catalogo.values())


def obter(estilo_id, estilos_dir=None):
    for e in listar(estilos_dir):
        if e["id"] == estilo_id:
            return e
    return copy.deepcopy(ESTILOS_EMBUTIDOS["papercraft-stopmotion"])


def obter_receita(receita_id):
    return dict(RECEITAS.get(receita_id) or RECEITAS["rapida"])


def listar_receitas():
    return [dict(v) for v in RECEITAS.values()]
