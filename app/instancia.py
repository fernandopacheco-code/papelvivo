# -*- coding: utf-8 -*-
"""Trava de uma instancia do PapelVivo.

Arquivo com lock do Windows (msvcrt), no diretorio de dados, para as
duas pastas de codigo nao subirem juntas. Nao grava PID: o Windows
solta o byte quando o processo dono morre, mesmo se for encerrado a forca.
"""
import os

_DONO = None


def caminho_padrao(dados_dir):
    return os.path.join(dados_dir, "instancia.lock")


def adquirir(caminho):
    """True se este processo ficou com a trava. O handle fica aberto."""
    global _DONO
    if _DONO is not None:
        return False
    if os.name != "nt":
        return True
    import msvcrt
    pasta = os.path.dirname(os.path.abspath(caminho))
    if pasta:
        os.makedirs(pasta, exist_ok=True)
    fh = open(caminho, "a+")
    try:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        fh.close()
        return False
    _DONO = fh
    return True


def soltar():
    """Solta a trava deste processo. O run.py nao chama isto no uso normal."""
    global _DONO
    if _DONO is None:
        return
    if os.name == "nt":
        import msvcrt
        try:
            _DONO.seek(0)
            msvcrt.locking(_DONO.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    try:
        _DONO.close()
    except OSError:
        pass
    _DONO = None
