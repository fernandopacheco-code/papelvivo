# -*- coding: utf-8 -*-
"""Sobe a conferencia num dados temporario, fora da porta 8771.

Nao chama desligar(): isso mataria quem estiver na porta do motor.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request

PORTA = 8776
PROIBIDO = os.path.abspath(r"E:\PapelVivo\dados")

ROTEIRO = """# Prova

- prompt_estilo: cut paper stop motion
- duracao_alvo_s: 1
- acabamento: nenhum

## Personagens

- Nara: pessoa de papel
  - corpo: humanoide
  - mestre: personagens/nara.png

## Cena 1 - Um gesto

- momento: um gesto
- base: bases/cena-01.png
- prato: bases/cena-01-prato.png
- acao: gira a cabeca

### Sequencia 1.1 - Gesto

- personagem: Nara
- ciclo: nenhum
- repeticoes: 1

| pose | deslocamento | quadros |
| --- | --- | --- |
| 1 | cabeca.giro +1 | 24 |

- duracao_s: 1
- total_poses: 1
- risco_mao: baixo

## Resumo

| cena | titulo | poses | segundos | risco_mao |
| --- | --- | --- | --- | --- |
| 1 | Um gesto | 1 | 1 | baixo |

- duracao_total_s: 1
- total_poses: 1
"""


def _preparar():
    tmp = os.path.abspath(tempfile.mkdtemp(prefix="pv-conferencia-"))
    if tmp == PROIBIDO or tmp.startswith(PROIBIDO + os.sep):
        raise SystemExit("temp caiu na pasta real de dados")
    os.environ["PAPELVIVO_DADOS_DIR"] = tmp
    os.environ["PAPELVIVO_BIBLIOTECA_DIR"] = os.path.join(tmp, "biblioteca")
    os.environ["PAPELVIVO_SAIDA_DIR"] = os.path.join(tmp, "saida")
    os.environ["PAPELVIVO_PROJETOS_DIR"] = os.path.join(tmp, "projetos")
    os.environ["PAPELVIVO_APP_PORT"] = str(PORTA)
    return tmp


def main():
    tmp = _preparar()
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if raiz not in sys.path:
        sys.path.insert(0, raiz)
    import app.server as server

    cfg = server.CFG
    for chave in ("dados_dir", "biblioteca_dir", "saida_dir", "projetos_dir", "logs_dir"):
        caminho = os.path.abspath(cfg[chave])
        if not caminho.startswith(tmp):
            raise SystemExit("CFG %s saiu do temp: %s" % (chave, cfg[chave]))

    httpd = None
    try:
        httpd = server._Servidor(("127.0.0.1", PORTA), server.Handler)
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SystemExit("porta %s ocupada: %s" % (PORTA, e))

    fio = threading.Thread(target=httpd.serve_forever, daemon=True)
    fio.start()
    base = "http://127.0.0.1:%d" % PORTA
    try:
        _rodar(base, tmp)
    finally:
        httpd.shutdown()
        httpd.server_close()
        shutil.rmtree(tmp, ignore_errors=True)
    print("smoke ok")
    return 0


def _pedir(base, metodo, caminho, corpo=None, token=None):
    dados = None
    headers = {}
    if corpo is not None:
        dados = json.dumps(corpo).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-PV-Token"] = token
    req = urllib.request.Request(base + caminho, data=dados, headers=headers, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _json(status, bruto, esperado=200):
    if status != esperado:
        raise SystemExit("HTTP %s (esperado %s): %s" % (status, esperado, bruto[:500]))
    return json.loads(bruto.decode("utf-8"))


def _rodar(base, tmp):
    status, bruto = _pedir(base, "GET", "/")
    html = bruto.decode("utf-8")
    if status != 200:
        raise SystemExit("GET / HTTP %s" % status)
    if "Guardar plano" not in html or "Estúdio antigo" not in html:
        raise SystemExit("a raiz nao serviu a conferencia")
    if "__PV_TOKEN__" in html:
        raise SystemExit("token nao foi embutido")
    m = re.search(r'<meta name="pv-token" content="([^"]+)">', html)
    if not m:
        raise SystemExit("meta do token ausente")
    token = m.group(1)

    status, bruto = _pedir(base, "GET", "/estudio")
    estudio = bruto.decode("utf-8")
    if "PapelVivo Studio" not in estudio:
        raise SystemExit("o estudio antigo nao respondeu")
    status, bruto = _pedir(base, "GET", "/conferencia")
    if b"Guardar plano" not in bruto:
        raise SystemExit("/conferencia nao serviu a tela nova")
    status, bruto = _pedir(base, "GET", "/static/conferencia.js")
    js = bruto.decode("utf-8")
    if "/api/heartbeat" not in js or "/api/adeus" not in js:
        raise SystemExit("o javascript nao bate o sinal de vida")

    status, bruto = _pedir(base, "POST", "/api/projetos", {"titulo": "Prova"})
    if status != 403:
        raise SystemExit("POST sem token passou: %s" % status)

    status, bruto = _pedir(base, "POST", "/api/heartbeat", {}, token)
    _json(status, bruto)

    criado = _json(*_pedir(base, "POST", "/api/projetos", {"titulo": "Prova da conferencia"}, token))
    slug = criado["projeto"]["id"]
    pasta = os.path.join(tmp, "projetos", slug)
    for rel in ("personagens/nara.png", "bases/cena-01.png", "bases/cena-01-prato.png"):
        caminho = os.path.join(pasta, *rel.split("/"))
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with open(caminho, "wb") as f:
            f.write(b"x")

    rel = _json(*_pedir(
        base, "POST", "/api/projetos/%s/conferir" % slug, {"texto": ROTEIRO}, token,
    ))
    if not rel.get("ok"):
        raise SystemExit("conferir falhou: %s" % rel.get("erros"))
    if rel["plano"]["totais"]["poses"] != 1:
        raise SystemExit("poses %s" % rel["plano"]["totais"])
    if os.path.exists(os.path.join(pasta, "plano.json")):
        raise SystemExit("conferir gravou plano.json")

    guardado = _json(*_pedir(
        base, "POST", "/api/projetos/%s/plano" % slug, {"confirmar": False}, token,
    ))
    if not guardado.get("escrito"):
        raise SystemExit("nao guardou: %s" % guardado)
    with open(os.path.join(pasta, "plano.json"), encoding="utf-8") as f:
        plano = json.load(f)
    if plano["totais"]["poses"] != 1:
        raise SystemExit("plano com poses %s" % plano["totais"])

    rel = _json(*_pedir(
        base, "POST", "/api/projetos/%s/conferir" % slug, {"texto": ROTEIRO}, token,
    ))
    if not rel.get("ok") or os.path.exists(os.path.join(pasta, "plano.json")):
        raise SystemExit("regravar o roteiro nao apagou o plano")

    log = os.path.join(tmp, "logs", "app-requisicoes.log")
    with open(log, encoding="utf-8") as f:
        texto = f.read()
    if "<roteiro " not in texto or "cabeca.giro" in texto:
        raise SystemExit("o log guardou o roteiro inteiro")

    lista = _json(*_pedir(base, "GET", "/api/projetos"))
    titulos = [p["titulo"] for p in lista["projetos"]]
    if "Prova da conferencia" not in titulos:
        raise SystemExit("lista: %s" % titulos)
    estados = [p["estado"] for p in lista["projetos"]]
    if "aguardando conferência" not in estados:
        raise SystemExit("estado: %s" % estados)


if __name__ == "__main__":
    sys.exit(main())
