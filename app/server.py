# -*- coding: utf-8 -*-
"""Servidor local do PapelVivo (somente biblioteca padrao).

Serve a interface Studio (static/), miniaturas otimizadas em cache,
imagens originais, streaming de video com HTTP Range (206), previa ao
vivo do motor e todas as rotas da API em 127.0.0.1.

Correcoes da engenharia reversa de 28/12/2026 aplicadas:
- F1: o despacho de rotas roda dentro de try/except envolvente: toda
  requisicao POST e registrada no log (inclusive as que quebram) e
  toda resposta de erro sai em JSON, nunca em conexao morta.
- F5/F14: o sinal de vida do app e o heartbeat explicito da pagina
  (POST /api/heartbeat, com token), medido em relogio monotonico
  (imune a suspensao do PC); nenhuma outra requisicao alimenta o
  vigia. A pagina avisa ao fechar (POST /api/adeus via sendBeacon);
  um adeus sem novo sinal em 8 s desliga tudo (recarregar a pagina
  cancela o adeus, porque o novo carregamento volta a bater).
- F7: rotas de acao (POST) exigem o token de sessao gerado na
  abertura (embutido na pagina servida) e rejeitam Origin estranho;
  corpo JSON invalido e rejeitado com 400 em vez de virar {}.
- F11: leitura do corpo tem timeout de socket (180 s).
- F13: o bind da porta tenta de novo por ~12 s antes de desistir.
- F20: corpo grande demais e rejeitado fechando a conexao.
- F21: a rotacao do log guarda 3 geracoes numeradas, dentro do lock.
"""
import base64
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(BASE, "static")
sys.path.insert(0, BASE)

from app import biblioteca, pos, projetos, risco  # noqa: E402
from app.config import carregar  # noqa: E402
from app.fila import Fila        # noqa: E402

CFG = carregar()
FILA = Fila(CFG)

_HTTPD = None
_TOKEN = secrets.token_urlsafe(24)
_INICIO_M = time.monotonic()
_BATIMENTO = [0.0]        # ultimo heartbeat da pagina (monotonico)
_ADEUS_EM = [0.0]         # quando a pagina avisou que fechou (monotonico)
_DESLIGANDO = [False]


def _bater():
    _BATIMENTO[0] = time.monotonic()
    _ADEUS_EM[0] = 0.0


def desligar_tudo():
    """Desliga motor e servidor: fechar o app fecha tudo."""
    if _DESLIGANDO[0]:
        return
    _DESLIGANDO[0] = True

    def _seq():
        try:
            FILA.motor.desligar()
        except Exception:
            pass
        httpd = _HTTPD
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass

    threading.Thread(target=_seq, daemon=True).start()


def _vigia_janela():
    """Vigia o sinal de vida da pagina (heartbeat com token).

    - Pagina fechada de verdade: o adeus chega e nenhum sinal novo
      aparece em 8 s -> desliga tudo (recarregar cancela o adeus).
    - Pagina sumida sem adeus (janela fechada a forca, renderer
      morto): 150 s sem heartbeat -> desliga tudo.
    - Nenhum heartbeat nunca: carencia de 300 s da abertura.
    Relogio monotonico: suspender o PC nao conta como silencio.
    """
    while True:
        time.sleep(2)
        if _DESLIGANDO[0]:
            return
        agora = time.monotonic()
        if _ADEUS_EM[0] and agora - _ADEUS_EM[0] > 8:
            desligar_tudo()
            return
        if _BATIMENTO[0]:
            if agora - _BATIMENTO[0] > 150:
                desligar_tudo()
                return
        elif agora - _INICIO_M > 300:
            desligar_tudo()
            return

_MAX_BODY = 256 * 1024 * 1024  # 256 MB (upload de ZIP com cenas)
_RE_RANGE = re.compile(r"bytes=(\d+)-(\d*)", re.IGNORECASE)
_RE_PROJETO = re.compile(
    r"^/api/projetos(?:/([a-z0-9]+(?:-[a-z0-9]+)*)(?:/(conferir|plano))?)?$"
)
_LOG_LOCK = threading.Lock()


def _registrar_requisicao(rota, corpo, status):
    """Registra todo POST de acao em dados/logs/app-requisicoes.log (F7)."""
    try:
        logs_dir = CFG.get("logs_dir")
        if not logs_dir:
            return
        os.makedirs(logs_dir, exist_ok=True)
        caminho = os.path.join(logs_dir, "app-requisicoes.log")
        resumo = {}
        if isinstance(corpo, dict):
            for k, v in corpo.items():
                if k == "_token":
                    continue
                if k == "conteudo_b64":
                    resumo[k] = "<zip %d chars>" % len(str(v or ""))
                elif k == "texto" and len(str(v or "")) > 200:
                    resumo[k] = "<roteiro %d chars>" % len(str(v or ""))
                else:
                    resumo[k] = v
        linha = "%s | POST %s | HTTP %d | %s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"),
            rota,
            status,
            json.dumps(resumo, ensure_ascii=False),
        )
        with _LOG_LOCK:
            # F21: rotacao numerada (3 geracoes), dentro do lock.
            try:
                if os.path.exists(caminho) and \
                        os.path.getsize(caminho) > 2 * 1024 * 1024:
                    antiga3 = caminho + ".old.3"
                    if os.path.exists(antiga3):
                        os.remove(antiga3)
                    if os.path.exists(caminho + ".old.2"):
                        os.replace(caminho + ".old.2", antiga3)
                    if os.path.exists(caminho + ".old"):
                        os.replace(caminho + ".old", caminho + ".old.2")
                    os.replace(caminho, caminho + ".old")
            except OSError:
                pass
            with open(caminho, "a", encoding="utf-8") as f:
                f.write(linha)
    except Exception:
        pass


def _enviar_bytes(handler, status, tipo, dados, headers_extra=None):
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", tipo)
        handler.send_header("Content-Length", str(len(dados)))
        if headers_extra:
            for k, v in headers_extra.items():
                handler.send_header(k, v)
        handler.end_headers()
        handler.wfile.write(dados)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass


def _json(handler, obj, status=200):
    corpo = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    _enviar_bytes(
        handler, status, "application/json; charset=utf-8", corpo,
        {"Cache-Control": "no-store"},
    )


def _arquivo(handler, caminho, tipo=None, cache="max-age=3600"):
    if not os.path.exists(caminho):
        handler.send_error(404)
        return
    tipo = tipo or mimetypes.guess_type(caminho)[0] or "application/octet-stream"
    try:
        with open(caminho, "rb") as f:
            dados = f.read()
    except OSError:
        handler.send_error(404)
        return
    if os.path.abspath(caminho).startswith(os.path.abspath(STATIC)):
        cache = "no-store"
    _enviar_bytes(handler, 200, tipo, dados, {"Cache-Control": cache})


def _pagina(handler, nome):
    """Serve um HTML de static/ com o token de sessao embutido (F7)."""
    caminho = os.path.join(STATIC, nome)
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            html = f.read()
    except OSError:
        handler.send_error(404)
        return
    html = html.replace("__PV_TOKEN__", _TOKEN)
    _enviar_bytes(handler, 200, "text/html; charset=utf-8",
                  html.encode("utf-8"), {"Cache-Control": "no-store"})


def _pagina_inicial(handler):
    _pagina(handler, "index.html")


def _atender_projeto_get(handler, rota):
    m = _RE_PROJETO.fullmatch(rota)
    if not m:
        return False
    slug, acao = m.group(1), m.group(2)
    if acao:
        _json(handler, {"ok": False, "erro": "Rota desconhecida."}, 404)
        return True
    raiz = CFG["projetos_dir"]
    if not slug:
        _json(handler, {"ok": True, "projetos": projetos.listar(raiz)})
        return True
    item = projetos.obter(raiz, slug)
    if item is None:
        _json(handler, {"ok": False, "erro": "Projeto nao encontrado."}, 404)
    else:
        _json(handler, {"ok": True, "projeto": item})
    return True


def _post_projeto(handler, rota, corpo, resp):
    m = _RE_PROJETO.fullmatch(rota)
    if not m:
        resp({"ok": False, "erro": "Rota desconhecida."}, 404)
        return
    slug, acao = m.group(1), m.group(2)
    raiz = CFG["projetos_dir"]
    if not slug and not acao:
        titulo = corpo.get("titulo")
        if not isinstance(titulo, str):
            resp({"ok": False, "erro": "falta o titulo"}, 400)
            return
        try:
            meta = projetos.criar(raiz, titulo)
        except ValueError as e:
            resp({"ok": False, "erro": str(e)}, 400)
            return
        resp({"ok": True, "projeto": meta})
        return
    if slug and acao == "conferir":
        texto = corpo.get("texto")
        if not isinstance(texto, str):
            resp({"ok": False, "erro": "falta o roteiro"}, 400)
            return
        rel = projetos.conferir_projeto(raiz, slug, texto)
        if rel is None:
            resp({"ok": False, "erro": "Projeto nao encontrado."}, 404)
            return
        resp(rel)
        return
    if slug and acao == "plano":
        rel = projetos.guardar_plano(raiz, slug, corpo.get("confirmar") is True)
        if rel is None:
            resp({"ok": False, "erro": "Projeto nao encontrado."}, 404)
            return
        status = 200 if rel["ok"] or rel.get("precisa_confirmacao") else 400
        resp(rel, status)
        return
    resp({"ok": False, "erro": "Rota desconhecida."}, 404)


def _video_range(handler, caminho):
    """Serve MP4 com suporte a HTTP Range (seek / quadro a quadro no player)."""
    if not os.path.exists(caminho):
        handler.send_error(404)
        return
    tamanho = os.path.getsize(caminho)
    rng = handler.headers.get("Range")
    inicio = 0
    fim = tamanho - 1
    status = 200
    if rng:
        m = _RE_RANGE.match(rng.strip())
        if m:
            inicio = int(m.group(1))
            fim = int(m.group(2)) if m.group(2) else tamanho - 1
            fim = min(fim, tamanho - 1)
            if inicio > fim or inicio >= tamanho:
                handler.send_response(416)
                handler.send_header("Content-Range", "bytes */%d" % tamanho)
                handler.end_headers()
                return
            status = 206
    comprimento = fim - inicio + 1
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", "video/mp4")
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Content-Length", str(comprimento))
        handler.send_header("Cache-Control", "no-store")
        if status == 206:
            handler.send_header("Content-Range", "bytes %d-%d/%d" % (inicio, fim, tamanho))
        handler.end_headers()
        with open(caminho, "rb") as f:
            f.seek(inicio)
            restante = comprimento
            while restante > 0:
                bloco = f.read(min(256 * 1024, restante))
                if not bloco:
                    break
                handler.wfile.write(bloco)
                restante -= len(bloco)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass


def _caminho_cena(hid, arquivo):
    h = biblioteca.achar(hid, biblioteca_dir=CFG["biblioteca_dir"])
    if not h:
        return None
    caminho = os.path.join(h["pasta"], arquivo)
    if os.path.dirname(os.path.abspath(caminho)) != os.path.abspath(h["pasta"]):
        return None
    if not os.path.exists(caminho):
        return None
    return caminho


def _escolher_pasta_windows():
    if os.name != "nt":
        return None
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$d.Description = 'Escolha a pasta da historia (com cena-01.jpg, cenas.json / LISTA.md)';"
        "$d.ShowNewFolderButton = $false;"
        "if ($d.ShowDialog() -eq 'OK') { Write-Output $d.SelectedPath }"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True, text=True, timeout=120,
        )
        caminho = (r.stdout or "").strip()
        return caminho or None
    except Exception:
        return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        # F11: leitura de corpo nao pendura a thread para sempre.
        try:
            self.connection.settimeout(180)
        except OSError:
            pass

    def _ler_corpo(self):
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if tamanho < 0 or tamanho > _MAX_BODY:
            return None
        return self.rfile.read(tamanho) if tamanho else b""

    def _origem_ok(self):
        origem = self.headers.get("Origin")
        if not origem:
            return True
        return origem.startswith("http://127.0.0.1") or \
            origem.startswith("http://localhost")

    def _token_ok(self, corpo=None):
        if self.headers.get("X-PV-Token") == _TOKEN:
            return True
        if isinstance(corpo, dict) and corpo.get("_token") == _TOKEN:
            return True
        return False

    # ---------------- GET ----------------
    def do_GET(self):
        try:
            self._despachar_get()
        except Exception as e:  # F1: nunca derrubar a conexao em silencio
            _json(self, {"ok": False, "erro": "Erro interno: %s" % e}, 500)

    def _despachar_get(self):
        rota = urlparse(self.path).path
        if rota in ("/", "/conferencia", "/conferencia.html"):
            _pagina(self, "conferencia.html")
        elif rota in ("/estudio", "/index.html"):
            _pagina(self, "index.html")
        elif _atender_projeto_get(self, rota):
            return
        elif rota.startswith("/static/"):
            nome = os.path.basename(rota)
            _arquivo(self, os.path.join(STATIC, nome))
        elif rota == "/api/ping":
            _json(self, {"ok": True, "app": "PapelVivo"})
        elif rota == "/api/estado":
            _json(self, FILA.visao())
        elif rota == "/api/motor/log":
            _json(self, {"log": FILA.motor.ler_log(100)})
        elif rota == "/api/preview":
            img, mime, seq = FILA.obter_preview()
            if not img:
                _enviar_bytes(self, 204, "text/plain", b"", {"Cache-Control": "no-store"})
            else:
                _enviar_bytes(self, 200, mime, img,
                              {"Cache-Control": "no-store", "X-Preview-Seq": str(seq)})
        elif rota.startswith("/thumb/"):
            partes = rota.split("/")
            if len(partes) == 4:
                hid, arquivo = unquote(partes[2]), unquote(partes[3])
                orig = _caminho_cena(hid, arquivo)
                if orig:
                    thumb = os.path.join(CFG["thumbs_dir"], hid, arquivo + ".jpg")
                    if not os.path.exists(thumb) or os.path.getmtime(thumb) < os.path.getmtime(orig):
                        pos.gerar_miniatura(orig, thumb)
                    _arquivo(self, thumb if os.path.exists(thumb) else orig)
                    return
            _enviar_bytes(self, 404, "text/plain", b"Not found")
        elif rota.startswith("/quadro/"):
            # Quadros de amostra das tentativas (portao de qualidade),
            # confinados a thumbs/tentativas/<hid>/ pelo nome do arquivo.
            partes = rota.split("/")
            if len(partes) == 4:
                hid, arquivo = unquote(partes[2]), unquote(partes[3])
                caminho = os.path.join(CFG["thumbs_dir"], "tentativas",
                                       hid, os.path.basename(arquivo))
                base = os.path.abspath(os.path.join(
                    CFG["thumbs_dir"], "tentativas", hid))
                if os.path.dirname(os.path.abspath(caminho)) == base \
                        and os.path.exists(caminho):
                    _arquivo(self, caminho, "image/jpeg",
                             cache="max-age=3600")
                    return
            _enviar_bytes(self, 404, "text/plain", b"Not found")
        elif rota.startswith("/cena/"):
            partes = rota.split("/")
            if len(partes) == 4:
                hid, arquivo = unquote(partes[2]), unquote(partes[3])
                orig = _caminho_cena(hid, arquivo)
                if orig:
                    _arquivo(self, orig)
                    return
            _enviar_bytes(self, 404, "text/plain", b"Not found")
        elif rota.startswith("/video/"):
            partes = rota.split("/")
            if len(partes) == 4:
                hid, num = unquote(partes[2]), unquote(partes[3])
                st = FILA.estado_cena(hid, num)
                arq = st.get("saida") or os.path.join(
                    CFG["saida_dir"], "%s-cena-%s.mp4" % (hid, num)
                )
                # Cena em revisao: o player mostra a tentativa que
                # esta aguardando a decisao (ainda nao publicada).
                if st.get("status") == "revisao":
                    tent = FILA.tentativa_aguardando(st)
                    if tent and tent.get("video") \
                            and os.path.exists(tent["video"]):
                        arq = tent["video"]
                if os.path.exists(arq):
                    _video_range(self, arq)
                    return
            _enviar_bytes(self, 404, "text/plain", b"Not found")
        else:
            _enviar_bytes(self, 404, "text/plain", b"Not found")

    # ---------------- POST ----------------
    def do_POST(self):
        rota = urlparse(self.path).path
        corpo = {}
        try:
            bruto = self._ler_corpo()
            if bruto is None:
                # F20: rejeitar fechando a conexao (nao envenena o keep-alive)
                self.close_connection = True
                _registrar_requisicao(rota, {}, 400)
                _json(self, {"ok": False, "erro": "Requisicao invalida ou grande demais."}, 400)
                return
            if bruto.strip():
                try:
                    corpo = json.loads(bruto.decode("utf-8"))
                except Exception:
                    # F7: corpo invalido nao executa nada
                    _registrar_requisicao(rota, {}, 400)
                    _json(self, {"ok": False, "erro": "Corpo JSON invalido."}, 400)
                    return
                if not isinstance(corpo, dict):
                    corpo = {}
            if not self._origem_ok():
                _registrar_requisicao(rota, corpo, 403)
                _json(self, {"ok": False, "erro": "Origem nao permitida."}, 403)
                return
            if not self._token_ok(corpo):
                _registrar_requisicao(rota, corpo, 403)
                _json(self, {"ok": False, "erro": "Sessao invalida. Recarregue a pagina do app."}, 403)
                return
            _bater()
            self._despachar_post(rota, corpo)
        except Exception as e:  # F1: registra e responde, nunca some
            try:
                _registrar_requisicao(rota, corpo, 500)
            except Exception:
                pass
            _json(self, {"ok": False, "erro": "Erro interno: %s" % e}, 500)

    def _despachar_post(self, rota, corpo):
        def resp(obj, status=200):
            _registrar_requisicao(rota, corpo, status)
            _json(self, obj, status)

        if rota == "/api/heartbeat":
            # Sem registro no log de requisicoes: bate a cada 5 s e
            # afogaria o sinal das acoes de verdade.
            _json(self, {"ok": True})
        elif rota == "/api/adeus":
            _ADEUS_EM[0] = time.monotonic()
            resp({"ok": True})
        elif rota == "/api/animar":
            ok = FILA.animar(corpo.get("historia", ""), corpo.get("cena", ""))
            resp({"ok": ok})
        elif rota == "/api/animar-historia":
            n = FILA.animar_historia(corpo.get("historia", ""))
            resp({"ok": True, "na_fila": n})
        elif rota == "/api/animar-tudo":
            n, m = FILA.animar_tudo()
            resp({"ok": True, "na_fila": n, "historias": m})
        elif rota == "/api/cancelar":
            FILA.cancelar()
            resp({"ok": True})
        elif rota == "/api/fila/pausar":
            FILA.pausar()
            resp({"ok": True, "pausada": True})
        elif rota == "/api/fila/retomar":
            FILA.retomar()
            resp({"ok": True, "pausada": False})
        elif rota == "/api/cena/comando":
            ok = biblioteca.salvar_comando(
                CFG["biblioteca_dir"], corpo.get("historia", ""),
                corpo.get("cena", ""), corpo.get("movimento"),
                corpo.get("prompt"))
            resp({"ok": ok})
        elif rota == "/api/cena/ajustar":
            ok, msg = FILA.ajustar_e_reanimar(
                corpo.get("historia", ""), corpo.get("cena", ""),
                corpo.get("ajuste", ""), corpo.get("modificadores") or [])
            resp({"ok": ok, "mensagem": msg}, 200 if ok else 400)
        elif rota == "/api/cena/verificar":
            # Verificador de risco de comando: so avisa, nunca bloqueia.
            analise = risco.analisar(corpo.get("movimento"),
                                     corpo.get("prompt"))
            resp({"ok": True, "nivel": analise["nivel"],
                  "achados": analise["achados"]})
        elif rota == "/api/cena/aprovar":
            ok, msg = FILA.aprovar_cena(
                corpo.get("historia", ""), corpo.get("cena", ""))
            resp({"ok": ok, "mensagem": msg}, 200 if ok else 400)
        elif rota == "/api/cena/rejeitar":
            ok, msg = FILA.rejeitar_cena(
                corpo.get("historia", ""), corpo.get("cena", ""))
            resp({"ok": ok, "mensagem": msg}, 200 if ok else 400)
        elif rota == "/api/cena/nova-tentativa":
            ok, msg = FILA.nova_tentativa(
                corpo.get("historia", ""), corpo.get("cena", ""))
            resp({"ok": ok, "mensagem": msg}, 200 if ok else 400)
        elif rota == "/api/cena/apagar":
            ok, msg = FILA.apagar_animacao(
                corpo.get("historia", ""), corpo.get("cena", ""))
            resp({"ok": ok, "mensagem": msg}, 200 if ok else 400)
        elif rota == "/api/historia/config":
            ok = biblioteca.salvar_historia_meta(
                CFG["biblioteca_dir"], corpo.get("historia", ""),
                estilo=corpo.get("estilo"),
                receita=corpo.get("receita"),
                arquivada=corpo.get("arquivada"),
                titulo=corpo.get("titulo"),
                referencia=corpo.get("referencia"),
            )
            resp({"ok": ok}, 200 if ok else 404)
        elif rota == "/api/historia/remover":
            ok, msg = FILA.remover_historia(corpo.get("historia", ""))
            resp({"ok": ok, "mensagem": msg}, 200 if ok else 400)
        elif rota == "/api/historia/juntar":
            ok, msg, caminho = FILA.juntar_historia(corpo.get("historia", ""))
            resp({"ok": ok, "mensagem": msg, "saida": caminho},
                 200 if ok else 400)
        elif rota == "/api/historia/importar-pasta":
            try:
                h = biblioteca.importar_pasta(
                    CFG["biblioteca_dir"], corpo.get("pasta", ""),
                    titulo=corpo.get("titulo"),
                    referencia=corpo.get("referencia"),
                    estilo=corpo.get("estilo"),
                    receita=corpo.get("receita"),
                )
                resp({"ok": True, "historia": h["id"],
                      "titulo": h["titulo"], "cenas": len(h["cenas"])})
            except Exception as e:
                resp({"ok": False, "erro": str(e)}, 400)
        elif rota == "/api/historia/importar-zip":
            try:
                b64 = corpo.get("conteudo_b64") or ""
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                zbytes = base64.b64decode(b64)
                h = biblioteca.importar_zip(
                    CFG["biblioteca_dir"], zbytes,
                    nome_arquivo=corpo.get("nome") or "nova-historia.zip",
                    titulo=corpo.get("titulo"),
                    referencia=corpo.get("referencia"),
                    estilo=corpo.get("estilo"),
                    receita=corpo.get("receita"),
                )
                resp({"ok": True, "historia": h["id"],
                      "titulo": h["titulo"], "cenas": len(h["cenas"])})
            except Exception as e:
                resp({"ok": False, "erro": str(e)}, 400)
        elif rota == "/api/escolher-pasta":
            pasta = _escolher_pasta_windows()
            resp({"ok": bool(pasta), "pasta": pasta})
        elif rota == "/api/config":
            if "modo_leve" in corpo:
                FILA.aplicar_modo_leve(bool(corpo["modo_leve"]))
            if "receita_padrao" in corpo:
                FILA.aplicar_receita_padrao(corpo["receita_padrao"])
            resp({"ok": True, "modo_leve": CFG["modo_leve"],
                  "receita_padrao": CFG["receita_padrao"]})
        elif rota == "/api/motor/ligar":
            threading.Thread(target=FILA.motor.garantir, daemon=True).start()
            resp({"ok": True})
        elif _RE_PROJETO.fullmatch(rota):
            _post_projeto(self, rota, corpo, resp)
        elif rota == "/api/desligar":
            resp({"ok": True})
            desligar_tudo()
        elif rota == "/api/abrir-pasta":
            qual = corpo.get("qual") or "saida"
            permitidas = {
                "saida": CFG["saida_dir"],
                "biblioteca": CFG["biblioteca_dir"],
                "logs": CFG["logs_dir"],
            }
            destino = permitidas.get(qual)
            if not destino:
                resp({"ok": False, "erro": "Pasta nao autorizada."}, 403)
                return
            try:
                os.makedirs(destino, exist_ok=True)
                if os.name == "nt":
                    os.startfile(destino)  # noqa: S606
                else:
                    subprocess.Popen(["xdg-open", destino])
                resp({"ok": True})
            except Exception as e:
                resp({"ok": False, "erro": str(e)}, 500)
        else:
            resp({"ok": False, "erro": "Rota desconhecida."}, 404)


class _Servidor(ThreadingHTTPServer):
    # Sem reuso de endereco: um segundo servidor na mesma porta FALHA
    # na abertura em vez de dividir a porta em silencio (a trava de
    # instancia do run.py e a primeira linha de defesa).
    allow_reuse_address = False
    daemon_threads = True


def main(porta=None):
    global _HTTPD
    porta = porta or CFG["app_port"]
    servidor = None
    ultimo_erro = None
    # F13: religar rapido nao pode morrer por um so bind falho
    # (sockets da sessao anterior expirando); tenta por ~12 s.
    for _ in range(12):
        try:
            servidor = _Servidor(("127.0.0.1", porta), Handler)
            break
        except OSError as e:
            ultimo_erro = e
            time.sleep(1)
    if servidor is None:
        raise ultimo_erro
    _HTTPD = servidor
    threading.Thread(target=_vigia_janela, daemon=True).start()
    print("PapelVivo no ar em http://127.0.0.1:%d" % porta, flush=True)
    try:
        servidor.serve_forever()
    finally:
        FILA.motor.desligar()


if __name__ == "__main__":
    main()
