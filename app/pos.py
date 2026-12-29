# -*- coding: utf-8 -*-
"""Pos-producao, miniaturas em cache, concatenacao e conferencia de qualidade.

Padrao Papercraft Stop Motion:
  fps=12 (passo travado) -> upscale 1080x1920 lanczos -> ruido de papel
  (noise alls=6) -> fps=24 (container) -> libx264 crf17, faststart.

Outros estilos (ex.: canais dark) aplicam seu proprio filtro definido em
app/estilos.py mantendo saida vertical 1080x1920.
"""
import glob
import json
import os
import shutil
import subprocess
import time

from . import estilos as estilos_mod

FILTRO = estilos_mod.ESTILOS_EMBUTIDOS["papercraft-stopmotion"]["filtro_pos"]


class ErroPos(Exception):
    pass


def _kwargs_subprocesso(prioridade_baixa=True):
    kwargs = {"capture_output": True, "text": True}
    if os.name == "nt" and prioridade_baixa:
        below_normal = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        kwargs["creationflags"] = below_normal | no_win
    return kwargs


def achar_ffmpeg():
    for nome in ("ffmpeg", "ffmpeg.exe"):
        p = shutil.which(nome)
        if p:
            return p
    padrao = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                          "Microsoft", "WinGet", "Packages")
    for cand in glob.glob(os.path.join(
            padrao, "Gyan.FFmpeg_*", "ffmpeg-*-full_build", "bin", "ffmpeg.exe")):
        return cand
    return None


def achar_ffprobe(ffmpeg=None):
    for nome in ("ffprobe", "ffprobe.exe"):
        p = shutil.which(nome)
        if p:
            return p
    if ffmpeg:
        for nome in ("ffprobe.exe", "ffprobe"):
            cand = os.path.join(os.path.dirname(ffmpeg), nome)
            if os.path.exists(cand):
                return cand
    padrao = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                          "Microsoft", "WinGet", "Packages")
    for cand in glob.glob(os.path.join(
            padrao, "Gyan.FFmpeg_*", "ffmpeg-*-full_build", "bin", "ffprobe.exe")):
        return cand
    return None


def sondar(caminho, ffprobe=None):
    """Retorna {largura, altura, duracao, tamanho} ou None."""
    ffprobe = ffprobe or achar_ffprobe()
    if not ffprobe or not os.path.exists(caminho):
        return None
    try:
        saida = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height",
             "-show_entries", "format=duration,size",
             "-of", "json", caminho],
            timeout=60, **_kwargs_subprocesso(prioridade_baixa=False))
        dados = json.loads(saida.stdout or "{}")
        stream = (dados.get("streams") or [{}])[0]
        fmt = dados.get("format") or {}
        return {
            "largura": int(stream.get("width") or 0),
            "altura": int(stream.get("height") or 0),
            "duracao": float(fmt.get("duration") or 0),
            "tamanho": int(fmt.get("size") or os.path.getsize(caminho)),
        }
    except Exception:
        return None


def conferir(caminho, largura, altura, dur_min, dur_max, tam_min,
             ffprobe=None):
    """Retorna lista de problemas (vazia = aprovado)."""
    info = sondar(caminho, ffprobe)
    if info is None:
        return ["nao consegui ler o arquivo gerado"]
    problemas = []
    if (info["largura"], info["altura"]) != (largura, altura):
        problemas.append("tamanho da imagem %dx%d, esperado %dx%d"
                         % (info["largura"], info["altura"], largura, altura))
    if not (dur_min <= info["duracao"] <= dur_max):
        problemas.append("duracao %.1f s, esperada entre %.1f e %.1f s"
                         % (info["duracao"], dur_min, dur_max))
    if info["tamanho"] < tam_min:
        problemas.append("arquivo pequeno demais (%d KB)"
                         % (info["tamanho"] // 1024))
    return problemas


def _faixa_duracao(frames, fps=25):
    """Faixa esperada pela receita: duracao = frames/fps, com folga."""
    try:
        esperada = float(frames) / float(fps or 25)
    except Exception:
        esperada = 0
    if esperada:
        faixa = (round(esperada * 0.72, 1), round(esperada * 1.32, 1))
        if frames and frames <= 55:
            return faixa, faixa, 45 * 1024, 70 * 1024
        return faixa, faixa, 100 * 1024, 150 * 1024
    if frames and frames <= 55:
        return (1.4, 2.7), (1.3, 2.8), 45 * 1024, 70 * 1024
    return (3.2, 4.6), (3.0, 5.0), 100 * 1024, 150 * 1024


def conferir_bruto(caminho, ffprobe=None, frames=97, fps=25):
    (dmin, dmax), _, tam_b, _ = _faixa_duracao(frames, fps)
    return conferir(caminho, 576, 1024, dmin, dmax, tam_b, ffprobe)


def conferir_final(caminho, ffprobe=None, frames=97, fps=25):
    _, (dmin, dmax), _, tam_f = _faixa_duracao(frames, fps)
    return conferir(caminho, 1080, 1920, dmin, dmax, tam_f, ffprobe)


def processar(bruto, destino, ffmpeg=None, estilo=None, modo_leve=False):
    """Roda o ffmpeg da pos. Retorna o destino; levanta ErroPos."""
    ffmpeg = ffmpeg or achar_ffmpeg()
    if not ffmpeg:
        raise ErroPos("Nao achei o FFmpeg neste computador. Ele e quem faz "
                      "o acabamento do video; avise o Jarvis.")
    est = estilo or estilos_mod.obter("papercraft-stopmotion")
    filtro = est.get("filtro_pos") or FILTRO
    crf = str(int(est.get("crf", 17)))
    preset = "medium" if modo_leve else "slow"
    threads = "2" if modo_leve else "4"

    os.makedirs(os.path.dirname(destino), exist_ok=True)
    tmp = destino + ".tmp.mp4"
    cmd = [ffmpeg, "-y", "-i", bruto, "-vf", filtro,
           "-threads", threads,
           "-c:v", "libx264", "-crf", crf, "-preset", preset,
           "-movflags", "+faststart", tmp]
    proc = subprocess.run(cmd, timeout=1200, **_kwargs_subprocesso(True))
    if proc.returncode != 0:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        rabo = (proc.stderr or "")[-600:]
        raise ErroPos("O acabamento do video falhou. Detalhe tecnico: " + rabo)
    os.replace(tmp, destino)
    return destino


def gerar_miniatura(origem, destino, largura=270, ffmpeg=None):
    """Gera miniatura JPEG leve em cache para a grade carregar rapido."""
    ffmpeg = ffmpeg or achar_ffmpeg()
    if not ffmpeg or not os.path.exists(origem):
        return False
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    tmp = destino + ".tmp.jpg"
    cmd = [ffmpeg, "-y", "-i", origem,
           "-vf", "scale=%d:-2" % int(largura),
           "-q:v", "4", "-frames:v", "1", tmp]
    try:
        proc = subprocess.run(cmd, timeout=30, **_kwargs_subprocesso(True))
        if proc.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, destino)
            return True
    except Exception:
        pass
    if os.path.exists(tmp):
        try:
            os.remove(tmp)
        except OSError:
            pass
    return False


def extrair_quadros(video, pasta_destino, prefixo, fracoes=(0.1, 0.5, 0.9),
                      largura=360, ffmpeg=None):
    """Extrai quadros de amostra do video (inicio/meio/fim) como JPEG.

    Usado pelo portao de qualidade: a tentativa de animacao guarda
    3 quadros para o Fernando julgar sem precisar abrir o video.
    Retorna a lista de caminhos gerados (pode ser menor que as
    fracoes se algum quadro falhar; nunca levanta excecao).
    """
    ffmpeg = ffmpeg or achar_ffmpeg()
    if not ffmpeg or not os.path.exists(video):
        return []
    info = sondar(video)
    duracao = (info or {}).get("duracao") or 0
    if not duracao:
        # Sem sonda (ffprobe ausente), chuta pelos tempos fixos de
        # uma cena curta; o -ss alem do fim simplesmente nao gera.
        duracao = 4.0
    os.makedirs(pasta_destino, exist_ok=True)
    gerados = []
    for i, frac in enumerate(fracoes, 1):
        destino = os.path.join(pasta_destino, "%s-q%d.jpg" % (prefixo, i))
        tmp = destino + ".tmp.jpg"
        instante = max(0.0, min(duracao * frac, duracao - 0.05))
        cmd = [ffmpeg, "-y", "-ss", "%.2f" % instante, "-i", video,
               "-vf", "scale=%d:-2" % int(largura),
               "-q:v", "4", "-frames:v", "1", tmp]
        try:
            proc = subprocess.run(cmd, timeout=30, **_kwargs_subprocesso(True))
            if proc.returncode == 0 and os.path.exists(tmp) \
                    and os.path.getsize(tmp) > 0:
                os.replace(tmp, destino)
                gerados.append(destino)
                continue
        except Exception:
            pass
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return gerados


def juntar_cenas(caminhos_videos, destino, ffmpeg=None):
    """Une cenas prontas da historia num unico MP4 vertical sem re-encodar."""
    ffmpeg = ffmpeg or achar_ffmpeg()
    if not ffmpeg:
        raise ErroPos("Nao achei o FFmpeg para juntar a historia.")
    if not caminhos_videos:
        raise ErroPos("Nao ha cenas prontas para juntar.")
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    lista_path = destino + ".concat.txt"
    tmp = destino + ".tmp.mp4"
    try:
        with open(lista_path, "w", encoding="utf-8") as f:
            for c in caminhos_videos:
                seg = os.path.abspath(c).replace("'", "'\\''")
                f.write("file '%s'\n" % seg)
        cmd = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", lista_path,
               "-c", "copy", "-movflags", "+faststart", tmp]
        proc = subprocess.run(cmd, timeout=300, **_kwargs_subprocesso(True))
        if proc.returncode != 0:
            rabo = (proc.stderr or "")[-600:]
            raise ErroPos("Falha ao juntar as cenas: " + rabo)
        # F23: nunca sobrescrever a montagem anterior sem backup.
        if os.path.exists(destino):
            bkp = "%s.bak-%s.mp4" % (
                destino[:-4] if destino.lower().endswith(".mp4") else destino,
                time.strftime("%Y%m%d-%H%M%S"))
            try:
                shutil.copy2(destino, bkp)
            except Exception:
                pass
        os.replace(tmp, destino)
        return destino
    finally:
        for p in (lista_path, tmp):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
