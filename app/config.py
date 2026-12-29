# -*- coding: utf-8 -*-
"""Configuracao do PapelVivo.

Le config.json ao lado do run.py. Todos os caminhos e preferencias
podem ser trocados sem tocar no codigo. Variaveis de ambiente
PAPELVIVO_* sobrescrevem qualquer valor (inclusive caminhos de dados e
estado, garantindo isolamento completo nos testes).
"""
import json
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _padrao_saida():
    home = os.path.expanduser("~")
    return os.path.join(home, "Desktop", "Videos editados")


PADROES = {
    "comfy_dir": r"E:\ComfyUI_windows_portable",
    "comfy_port": 8188,
    "app_port": 8771,
    "saida_dir": _padrao_saida(),
    "biblioteca_dir": os.path.join(BASE, "dados", "biblioteca"),
    "dados_dir": os.path.join(BASE, "dados"),
    "logs_dir": None,
    "brutos_dir": None,
    "thumbs_dir": None,
    "estilos_dir": None,
    "estado_path": None,
    "projetos_dir": None,
    "motor_timeout_s": 420,          # arranque do ComfyUI: ate 7 min
    "geracao_inatividade_s": 600,    # aborta se travar >10 min sem avanco
    "geracao_timeout_s": 5400,       # teto maximo absoluto (90 min)
    "pausa_entre_cenas_s": 2,        # respiro rapido entre cenas em lote
    "modo_leve": False,              # prioriza uso do PC durante o render
    "receita_padrao": "rapida",      # rapida (49q x 20p) | completa (97q x 30p)
    "estilo_padrao": "papercraft-stopmotion",
    # NESTA MAQUINA o decode do VAE roda na CPU (protecao de VRAM);
    # a chave mora nos PADROES de proposito: desligar so editando o
    # config.json a mao, nunca por acidente de interface.
    "vae_cpu": True,
}

_CAMPOS_PERSISTIVEIS = (
    "comfy_dir", "comfy_port", "app_port", "saida_dir", "biblioteca_dir",
    "modo_leve", "receita_padrao", "estilo_padrao", "pausa_entre_cenas_s",
)


def _caminho_config():
    return os.path.join(BASE, "config.json")


def carregar():
    cfg = dict(PADROES)
    caminho = _caminho_config()
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as f:
                cfg.update({k: v for k, v in json.load(f).items() if v is not None})
        except Exception:
            pass
    for chave in list(cfg):
        env = os.environ.get("PAPELVIVO_" + chave.upper())
        if env is None:
            continue
        if chave in ("modo_leve",):
            cfg[chave] = env.strip().lower() in ("1", "true", "sim", "yes")
        elif chave.endswith(("_port", "_s")):
            cfg[chave] = int(env)
        else:
            cfg[chave] = env
    cfg["base"] = BASE
    dados = cfg["dados_dir"]
    cfg["logs_dir"] = cfg["logs_dir"] or os.path.join(dados, "logs")
    cfg["brutos_dir"] = cfg["brutos_dir"] or os.path.join(dados, "brutos")
    cfg["thumbs_dir"] = cfg["thumbs_dir"] or os.path.join(dados, "thumbs")
    cfg["estilos_dir"] = cfg["estilos_dir"] or os.path.join(dados, "estilos")
    cfg["estado_path"] = cfg["estado_path"] or os.path.join(dados, "estado.json")
    cfg["projetos_dir"] = cfg.get("projetos_dir") or os.path.join(dados, "projetos")
    return cfg


def salvar_preferencias(atualizacoes):
    """Atualiza preferencias no config.json de forma atomica."""
    caminho = _caminho_config()
    atual = {}
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as f:
                atual = json.load(f) or {}
        except Exception:
            atual = {}
    for k, v in atualizacoes.items():
        if k in _CAMPOS_PERSISTIVEIS and v is not None:
            atual[k] = v
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(atual, f, ensure_ascii=False, indent=2)
    os.replace(tmp, caminho)
    return atual
