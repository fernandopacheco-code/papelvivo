# -*- coding: utf-8 -*-
"""Cliente da API local + WebSocket nativo do ComfyUI (somente stdlib).

Fluxo de uma cena:
  1. Envia a imagem via POST /upload/image;
  2. Abre WebSocket em ws://127.0.0.1:<porta>/ws?clientId=<id> (com fallback
     automatico para polling HTTP em /history se o WebSocket nao existir);
  3. Enfileira o workflow via POST /prompt;
  4. Acompanha eventos em tempo real: no em execucao, passo atual/total,
     ETA calculado por passo e imagens binarias de previa (latent2rgb);
  5. Baixa o video gerado via GET /view.
"""
import base64
import hashlib
import json
import mimetypes
import os
import socket
import struct
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlparse

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

NOMES_NOS = {
    "44": "Carregando LTX-Video na placa",
    "38": "Carregando codificador de texto",
    "6": "Lendo o comando da cena",
    "7": "Aplicando protecoes do estilo",
    "78": "Carregando imagem da cena",
    "77": "Travando o rosto e primeiro quadro",
    "69": "Condicionando ritmo do video",
    "73": "Preparando sampler",
    "71": "Calculando curva de passos",
    "72": "Gerando movimento",
    "8": "Decodificando quadros (VAE)",
    "80": "Montando video bruto",
    "81": "Salvando arquivo bruto",
    # Motor Wan 2.1 Fun InP (workflow_wan.py; ids do template oficial)
    "37": "Carregando Wan 2.1 na placa",
    "39": "Carregando VAE do Wan",
    "49": "Carregando visao do Wan",
    "52": "Carregando imagem inicial",
    "51": "Lendo a imagem inicial",
    "76": "Travando primeiro e ultimo quadro",
    "67": "Preparando sampler",
    "3": "Gerando movimento",
}


class ErroComfy(Exception):
    def __init__(self, simples, tecnico=""):
        super().__init__(simples)
        self.simples = simples
        self.tecnico = tecnico


class _WSCliente:
    """Cliente WebSocket RFC 6455 minimo em Python puro (somente socket)."""

    def __init__(self, url, timeout=5):
        p = urlparse(url)
        host = p.hostname or "127.0.0.1"
        port = p.port or 8188
        path = (p.path or "/") + (("?" + p.query) if p.query else "")
        self.sock = socket.create_connection((host, port), timeout=timeout)
        try:
            chave = base64.b64encode(os.urandom(16)).decode("ascii")
            req = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {chave}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
            self.sock.sendall(req)
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise ConnectionError("Handshake WebSocket encerrado")
                buf += chunk
            cab = buf.split(b"\r\n\r\n", 1)[0].decode("latin1")
            if " 101 " not in cab.splitlines()[0]:
                raise ConnectionError("Servidor recusou WebSocket: " + cab.splitlines()[0])
            esperado = base64.b64encode(
                hashlib.sha1((chave + _WS_GUID).encode("ascii")).digest()
            ).decode("ascii")
            if esperado not in cab:
                raise ConnectionError("Sec-WebSocket-Accept invalido")
            self._buf = bytearray(buf.split(b"\r\n\r\n", 1)[1])
            self.sock.settimeout(2.0)
        except Exception:
            try:
                self.sock.close()
            except Exception:
                pass
            raise

    def _ler_exato(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise EOFError("Conexao WebSocket fechada")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _enviar_frame(self, opcode, payload=b""):
        cab = bytearray([0x80 | opcode])
        n = len(payload)
        mask = os.urandom(4)
        if n < 126:
            cab.append(0x80 | n)
        elif n < 65536:
            cab.append(0x80 | 126)
            cab.extend(struct.pack("!H", n))
        else:
            cab.append(0x80 | 127)
            cab.extend(struct.pack("!Q", n))
        cab.extend(mask)
        mascarado = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(cab) + mascarado)

    def ler_mensagem(self):
        """Retorna (opcode, bytes) ou None em timeout."""
        try:
            b1, b2 = self._ler_exato(2)
        except socket.timeout:
            return None
        fin = (b1 & 0x80) != 0
        opcode = b1 & 0x0F
        masked = (b2 & 0x80) != 0
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._ler_exato(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._ler_exato(8))[0]
        mask = self._ler_exato(4) if masked else None
        dados = self._ler_exato(length) if length else b""
        if mask:
            dados = bytes(b ^ mask[i % 4] for i, b in enumerate(dados))

        if opcode == 0x9:  # ping -> pong
            self._enviar_frame(0xA, dados)
            return self.ler_mensagem()
        if opcode == 0x8:  # close
            raise EOFError("WebSocket encerrado pelo motor")

        partes = [dados]
        tipo_orig = opcode
        while not fin:
            b1, b2 = self._ler_exato(2)
            fin = (b1 & 0x80) != 0
            op = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._ler_exato(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._ler_exato(8))[0]
            mask = self._ler_exato(4) if masked else None
            d = self._ler_exato(length) if length else b""
            if mask:
                d = bytes(b ^ mask[i % 4] for i, b in enumerate(d))
            if op == 0x9:
                self._enviar_frame(0xA, d)
                continue
            partes.append(d)
        return tipo_orig, b"".join(partes)

    def fechar(self):
        try:
            self._enviar_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def _extrair_preview_binaria(payload):
    """Decodifica evento binario do ComfyUI -> (bytes_img, mime) ou None."""
    if len(payload) < 8:
        return None
    tipo_evento = struct.unpack("!I", payload[:4])[0]
    if tipo_evento == 1:  # PREVIEW_IMAGE
        fmt = struct.unpack("!I", payload[4:8])[0]
        mime = "image/png" if fmt == 2 else "image/jpeg"
        return payload[8:], mime
    if tipo_evento == 4 and len(payload) >= 12:  # PREVIEW_IMAGE_WITH_METADATA
        meta_len = struct.unpack("!I", payload[4:8])[0]
        inicio_img = 8 + meta_len
        if len(payload) <= inicio_img:
            return None
        img = payload[inicio_img:]
        mime = "image/png" if img.startswith(b"\x89PNG") else "image/jpeg"
        return img, mime
    return None


class Cliente:
    def __init__(self, base_url):
        self.base = base_url.rstrip("/")
        self.client_id = uuid.uuid4().hex

    def _ws_url(self):
        p = urlparse(self.base)
        return f"ws://{p.hostname}:{p.port or 8188}/ws?clientId={self.client_id}"

    def _req(self, caminho, dados=None, tipo=None, timeout=30):
        url = self.base + caminho
        headers = {}
        if tipo:
            headers["Content-Type"] = tipo
        req = urllib.request.Request(
            url, data=dados, headers=headers,
            method="POST" if dados is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                bruto = r.read()
        except urllib.error.HTTPError:
            raise
        except Exception as e:
            raise ErroComfy("Perdi a comunicacao com o motor no meio da tarefa.",
                            str(e))
        if tipo == "application/json" or caminho.startswith(("/history", "/queue", "/system")):
            try:
                return json.loads(bruto.decode("utf-8"))
            except Exception:
                return {}
        return bruto

    def enviar_imagem(self, caminho_arquivo):
        nome = os.path.basename(caminho_arquivo)
        with open(caminho_arquivo, "rb") as f:
            conteudo = f.read()
        boundary = "----papelvivo" + uuid.uuid4().hex
        mime = mimetypes.guess_type(nome)[0] or "image/jpeg"
        partes = [
            ("--" + boundary + "\r\n").encode(),
            ('Content-Disposition: form-data; name="image"; filename="%s"\r\n' % nome).encode(),
            ("Content-Type: %s\r\n\r\n" % mime).encode(),
            conteudo,
            ("\r\n--" + boundary + "\r\n").encode(),
            b'Content-Disposition: form-data; name="overwrite"\r\n\r\ntrue',
            ("\r\n--" + boundary + "--\r\n").encode(),
        ]
        corpo = b"".join(partes)
        req = urllib.request.Request(
            self.base + "/upload/image", data=corpo, method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                resp = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            raise ErroComfy("Nao consegui enviar a imagem da cena ao motor.", str(e))
        salvo = resp.get("name") or nome
        if resp.get("subfolder"):
            salvo = resp["subfolder"] + "/" + salvo
        return salvo

    def enfileirar(self, workflow):
        corpo = json.dumps({"prompt": workflow,
                            "client_id": self.client_id}).encode()
        try:
            resp = self._req("/prompt", corpo, "application/json", timeout=60)
        except urllib.error.HTTPError as e:
            detalhe = e.read().decode("utf-8", errors="replace")[:800]
            raise ErroComfy("O motor recusou a cena antes de comecar. "
                            "Detalhe tecnico nos detalhes.", detalhe)
        if not resp.get("prompt_id"):
            raise ErroComfy("O motor nao aceitou a cena.",
                            json.dumps(resp)[:800])
        return resp["prompt_id"]

    def acompanhar(self, prompt_id, timeout_s, ao_progresso=None,
                   ao_preview=None, deve_cancelar=None,
                   inatividade_s=600):
        """Acompanha em tempo real por WebSocket + fallback HTTP /history."""
        inicio = time.time()
        ultima_atividade = inicio
        ws = None
        try:
            ws = _WSCliente(self._ws_url(), timeout=3)
        except Exception:
            ws = None

        estado_exec = {
            "etapa": "Na fila do motor",
            "passo": 0,
            "total_passos": 0,
            "progresso": None,
            "inicio_sampler": None,
            "ultimo_passo_em": None,
            "tempos_passo": [],
        }

        def _emitir():
            if not ao_progresso:
                return
            agora = time.time()
            eta = None
            t_passo = None
            tempos = estado_exec["tempos_passo"]
            if tempos:
                t_passo = sum(tempos[-4:]) / len(tempos[-4:])
                rest = max(0, estado_exec["total_passos"] - estado_exec["passo"])
                eta = int(rest * t_passo)
            ao_progresso({
                "segundos": int(agora - inicio),
                "etapa": estado_exec["etapa"],
                "passo": estado_exec["passo"],
                "total_passos": estado_exec["total_passos"],
                "progresso": estado_exec["progresso"],
                "eta_s": eta,
                "tempo_passo_s": round(t_passo, 1) if t_passo else None,
            })

        ultimo_hist = 0.0
        try:
            while time.time() - inicio < timeout_s:
                if deve_cancelar and deve_cancelar():
                    return None
                if time.time() - ultima_atividade > inatividade_s:
                    raise ErroComfy(
                        "O motor ficou %d minutos sem dar sinal de avanco."
                        % (inatividade_s // 60)
                    )

                if ws is not None:
                    try:
                        msg = ws.ler_mensagem()
                    except Exception:
                        ws.fechar()
                        ws = None
                        msg = None
                    if msg is not None:
                        ultima_atividade = time.time()
                        op, payload = msg
                        if op == 1:
                            try:
                                ev = json.loads(payload.decode("utf-8"))
                            except Exception:
                                ev = {}
                            tipo = ev.get("type")
                            d = ev.get("data") or {}
                            if d.get("prompt_id") in (None, prompt_id):
                                if tipo == "executing":
                                    no = d.get("node")
                                    if no is None:
                                        # execucao concluiu; consulta history ja
                                        ultimo_hist = 0.0
                                    else:
                                        estado_exec["etapa"] = NOMES_NOS.get(
                                            str(no), "Processando no %s" % no)
                                        if str(no) in ("72", "3") and estado_exec["inicio_sampler"] is None:
                                            estado_exec["inicio_sampler"] = time.time()
                                            estado_exec["ultimo_passo_em"] = time.time()
                                        _emitir()
                                elif tipo == "progress":
                                    val = int(d.get("value") or 0)
                                    mx = int(d.get("max") or 0)
                                    agora = time.time()
                                    if val > estado_exec["passo"] and estado_exec["ultimo_passo_em"]:
                                        dt = agora - estado_exec["ultimo_passo_em"]
                                        if 0.2 < dt < 600:
                                            estado_exec["tempos_passo"].append(dt)
                                        estado_exec["ultimo_passo_em"] = agora
                                    elif estado_exec["ultimo_passo_em"] is None:
                                        estado_exec["ultimo_passo_em"] = agora
                                    estado_exec["passo"] = val
                                    estado_exec["total_passos"] = mx
                                    if mx > 0:
                                        estado_exec["progresso"] = round((val / mx) * 100.0, 1)
                                    _emitir()
                                elif tipo == "execution_interrupted":
                                    return None
                                elif tipo == "execution_error":
                                    no_t = d.get("node_type", "")
                                    exc = d.get("exception_message", "")
                                    raise ErroComfy(
                                        "O motor tropecou gerando a cena"
                                        + (" no passo %s" % no_t if no_t else "")
                                        + ". Nenhuma cena foi perdida.",
                                        "%s: %s" % (no_t, exc),
                                    )
                        elif op == 2 and ao_preview:
                            prev = _extrair_preview_binaria(payload)
                            if prev:
                                ao_preview(prev[0], prev[1])
                else:
                    time.sleep(1.5)

                if time.time() - ultimo_hist >= 2.0:
                    ultimo_hist = time.time()
                    hist = self._req("/history/" + prompt_id)
                    item = hist.get(prompt_id)
                    if item:
                        status = item.get("status", {})
                        if status.get("status_str") == "error":
                            if deve_cancelar and deve_cancelar():
                                return None
                            msg_e = self._mensagem_erro(item)
                            raise ErroComfy(msg_e[0], msg_e[1])
                        if status.get("completed"):
                            return item
                    _emitir()
        finally:
            if ws is not None:
                ws.fechar()

        raise ErroComfy("A geracao passou do tempo limite (%d minutos). "
                        "A cena nao foi perdida; tente de novo."
                        % (timeout_s // 60))

    def _mensagem_erro(self, item):
        for evento in item.get("status", {}).get("messages", []):
            if evento and evento[0] == "execution_error":
                d = evento[1] or {}
                tipo = d.get("node_type", "")
                exc = d.get("exception_message", "")
                simples = ("O motor tropecou gerando a cena"
                           + (" no passo %s" % tipo if tipo else "")
                           + ". Nenhuma cena foi perdida; tente de novo.")
                tecnico = "%s: %s" % (tipo, exc)
                return simples, tecnico
        return ("O motor parou no meio da geracao.",
                json.dumps(item.get("status", {}))[:800])

    def arquivo_gerado(self, item):
        outputs = item.get("outputs", {})
        for no in ("81",):
            saida = outputs.get(no) or {}
            for chave in ("images", "gifs", "videos"):
                for arq in saida.get(chave, []):
                    if arq.get("filename"):
                        return (arq["filename"], arq.get("subfolder", ""),
                                arq.get("type", "output"))
        for saida in outputs.values():
            for chave in ("images", "gifs", "videos"):
                for arq in (saida or {}).get(chave, []):
                    if arq.get("filename", "").lower().endswith(".mp4"):
                        return (arq["filename"], arq.get("subfolder", ""),
                                arq.get("type", "output"))
        raise ErroComfy("O motor terminou mas nao achei o video gerado.",
                        json.dumps(outputs)[:800])

    def baixar(self, filename, subfolder, tipo, destino):
        from urllib.parse import urlencode
        qs = urlencode({"filename": filename, "subfolder": subfolder,
                        "type": tipo})
        req = urllib.request.Request(self.base + "/view?" + qs)
        try:
            with urllib.request.urlopen(req, timeout=300) as r, \
                    open(destino, "wb") as f:
                while True:
                    bloco = r.read(1024 * 256)
                    if not bloco:
                        break
                    f.write(bloco)
        except Exception as e:
            raise ErroComfy("Nao consegui baixar o video gerado do motor.", str(e))
        return destino

    def interromper(self):
        try:
            self._req("/interrupt", b"{}", "application/json", timeout=5)
        except Exception:
            pass
        try:
            self._req("/queue", json.dumps({"clear": True}).encode(),
                      "application/json", timeout=5)
        except Exception:
            pass
