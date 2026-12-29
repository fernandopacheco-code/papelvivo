# -*- coding: utf-8 -*-
"""Pastas de projeto em dados/projetos.

Cria a pasta, grava o roteiro e, quando a conferencia fecha sem erro,
grava plano.json. Nao chama o motor e nao gera pose.
"""
import json
import os
import re
import unicodedata
from datetime import datetime

from app import estado as estado_mod
from app import roteiro

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _slugificar(texto):
    norm = unicodedata.normalize("NFKD", str(texto or ""))
    ascii_txt = norm.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_txt).strip("-")
    return slug or "historia"


def _atomico(caminho, texto):
    pasta = os.path.dirname(caminho)
    if pasta:
        os.makedirs(pasta, exist_ok=True)
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(texto)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, caminho)


def _atomico_json(caminho, dados):
    _atomico(caminho, json.dumps(dados, ensure_ascii=False, indent=2) + "\n")


def _pasta(raiz, slug):
    if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
        return None
    base = os.path.abspath(raiz)
    pasta = os.path.abspath(os.path.join(base, slug))
    try:
        if os.path.commonpath([base, pasta]) != base:
            return None
    except ValueError:
        return None
    if not os.path.isdir(pasta):
        return None
    if not os.path.isfile(os.path.join(pasta, "projeto.json")):
        return None
    return pasta


def _ler_meta(pasta):
    with open(os.path.join(pasta, "projeto.json"), encoding="utf-8") as f:
        meta = json.load(f)
    if not isinstance(meta, dict):
        raise ValueError("projeto.json invalido")
    return meta


def _estado(pasta):
    return "plano guardado" if os.path.isfile(os.path.join(pasta, "plano.json")) else "aguardando conferência"


def _esqueleto(titulo):
    return (
        "# %s\n\n"
        "- prompt_estilo:\n"
        "- duracao_alvo_s:\n"
        "- acabamento:\n\n"
        "## Personagens\n\n"
        "## Resumo\n" % titulo
    )


def listar(raiz):
    if not os.path.isdir(raiz):
        return []
    saida = []
    for nome in os.listdir(raiz):
        pasta = _pasta(raiz, nome)
        if pasta is None:
            continue
        try:
            meta = _ler_meta(pasta)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if meta.get("arquivado"):
            continue
        saida.append({
            "id": meta.get("id") or nome,
            "titulo": meta.get("titulo") or nome,
            "criado": meta.get("criado") or "",
            "arquivado": False,
            "tem_plano": os.path.isfile(os.path.join(pasta, "plano.json")),
            "estado": _estado(pasta),
        })
    saida.sort(key=lambda item: item.get("criado") or "", reverse=True)
    return saida


def criar(raiz, titulo):
    titulo = " ".join((titulo or "").split())
    if not titulo:
        raise ValueError("falta o titulo")
    os.makedirs(raiz, exist_ok=True)
    base = _slugificar(titulo)
    slug = base
    n = 2
    while os.path.exists(os.path.join(raiz, slug)):
        slug = "%s-%d" % (base, n)
        n += 1
    pasta = os.path.join(raiz, slug)
    os.makedirs(os.path.join(pasta, "bases"))
    os.makedirs(os.path.join(pasta, "personagens"))
    os.makedirs(os.path.join(pasta, "audio"))
    meta = {
        "id": slug,
        "titulo": titulo,
        "criado": datetime.now().astimezone().isoformat(timespec="seconds"),
        "arquivado": False,
    }
    _atomico_json(os.path.join(pasta, "projeto.json"), meta)
    _atomico(os.path.join(pasta, "roteiro.md"), _esqueleto(titulo))
    return meta


def obter(raiz, slug):
    pasta = _pasta(raiz, slug)
    if pasta is None:
        return None
    try:
        meta = _ler_meta(pasta)
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    caminho = os.path.join(pasta, "roteiro.md")
    try:
        with open(caminho, encoding="utf-8") as f:
            texto = f.read()
    except OSError:
        texto = ""
    return {
        "id": meta.get("id") or slug,
        "titulo": meta.get("titulo") or slug,
        "criado": meta.get("criado") or "",
        "arquivado": bool(meta.get("arquivado")),
        "tem_plano": os.path.isfile(os.path.join(pasta, "plano.json")),
        "estado": _estado(pasta),
        "roteiro": texto,
    }


def gravar_roteiro(raiz, slug, texto):
    pasta = _pasta(raiz, slug)
    if pasta is None:
        return None
    if not isinstance(texto, str):
        raise ValueError("falta o roteiro")
    _atomico(os.path.join(pasta, "roteiro.md"), texto)
    plano = os.path.join(pasta, "plano.json")
    if os.path.exists(plano):
        os.remove(plano)
    estado_mod.apagar(pasta)
    return pasta


def conferir_projeto(raiz, slug, texto):
    pasta = gravar_roteiro(raiz, slug, texto)
    if pasta is None:
        return None
    return roteiro.conferir(texto, pasta=pasta, nome_arquivo="roteiro.md")


def _documento(relatorio):
    plano = relatorio.get("plano") or {}
    personagens = []
    for pessoa in plano.get("personagens") or []:
        personagens.append({
            "nome": pessoa.get("nome") or "",
            "descricao": pessoa.get("descricao") or "",
            "corpo": pessoa.get("corpo") or "",
            "mestre": pessoa.get("mestre") or "",
        })
    cenas = []
    for cena in plano.get("cenas") or []:
        sequencias = []
        for seq in cena.get("sequencias") or []:
            poses = []
            for pose in seq.get("poses") or []:
                poses.append({
                    "indice": pose.get("indice"),
                    "deslocamento": pose.get("deslocamento"),
                    "quadros": pose.get("quadros"),
                    "gera": pose.get("gera"),
                    "linha": pose.get("linha"),
                    "frase": pose.get("frase"),
                })
            sequencias.append({
                "numero": seq.get("numero"),
                "nome": seq.get("nome"),
                "personagem": seq.get("personagem"),
                "corpo": seq.get("corpo"),
                "cadencia": seq.get("cadencia"),
                "ciclo": seq.get("ciclo"),
                "repeticoes": seq.get("repeticoes"),
                "risco": seq.get("risco"),
                "poses": poses,
                "total_poses": seq.get("total_poses"),
                "exibicoes": seq.get("exibicoes"),
                "quadros": seq.get("quadros"),
            })
        cenas.append({
            "numero": cena.get("numero"),
            "titulo": cena.get("titulo"),
            "momento": cena.get("momento"),
            "base": cena.get("base"),
            "prato": cena.get("prato"),
            "acao": cena.get("acao"),
            "duracao_s": cena.get("duracao_s"),
            "total_poses": cena.get("total_poses"),
            "exibicoes": cena.get("exibicoes"),
            "quadros": cena.get("quadros"),
            "risco_mao": cena.get("risco_mao"),
            "sequencias": sequencias,
        })
    totais = plano.get("totais") or {}
    return {
        "titulo": plano.get("titulo") or "",
        "cabecalho": plano.get("cabecalho") or {},
        "personagens": personagens,
        "cenas": cenas,
        "totais": {
            "duracao_s": totais.get("duracao_s"),
            "poses": totais.get("poses"),
            "quadros": totais.get("quadros"),
            "exibicoes": totais.get("exibicoes"),
        },
        "avisos": relatorio.get("avisos") or [],
    }


def _tem_alto(plano):
    for cena in (plano or {}).get("cenas") or []:
        if cena.get("risco_mao") == "alto":
            return True
    return False


def guardar_plano(raiz, slug, confirmar=False):
    """Rele o roteiro do disco. So grava plano.json sem erro.

    Risco alto pede confirmar=True. Com erro, nao grava mesmo confirmado.
    """
    pasta = _pasta(raiz, slug)
    if pasta is None:
        return None
    caminho = os.path.join(pasta, "roteiro.md")
    try:
        with open(caminho, encoding="utf-8") as f:
            texto = f.read()
    except OSError:
        texto = ""
    relatorio = roteiro.conferir(texto, pasta=pasta, nome_arquivo="roteiro.md")
    alto = _tem_alto(relatorio.get("plano"))
    if relatorio["erros"] or (alto and not confirmar):
        return {
            "ok": False,
            "escrito": False,
            "precisa_confirmacao": bool(alto and not relatorio["erros"] and not confirmar),
            "erros": relatorio["erros"],
            "avisos": relatorio["avisos"],
            "plano": relatorio["plano"],
        }
    documento = _documento(relatorio)
    _atomico_json(os.path.join(pasta, "plano.json"), documento)
    estado_mod.materializar_pasta(
        pasta, documento, roteiro_mtime=os.path.getmtime(caminho),
    )
    return {
        "ok": True,
        "escrito": True,
        "precisa_confirmacao": False,
        "erros": [],
        "avisos": relatorio["avisos"],
        "plano": relatorio["plano"],
    }
