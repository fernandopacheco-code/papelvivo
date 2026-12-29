# -*- coding: utf-8 -*-
"""PapelVivo - abre em janela propria de aplicativo (Chrome em modo app),
com servidor local embutido e protecao contra instancia duplicada.

Uso:
  python run.py            -> janela do app
  python run.py --browser  -> forca uma aba comum do navegador padrao

Nota (F22): no modo --browser (ou sem Chrome, quando cai para o
navegador padrao) nao ha janela propria para vigiar; quem encerra o
app nesses modos e o vigia de sinal de vida do servidor (heartbeat
da pagina): fechada a aba, o sinal para e tudo desliga.
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser

BASE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(BASE, "run.log")

# Rotaciona run.log se passar de 1 MB
if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 1024 * 1024:
    try:
        os.replace(LOG_PATH, LOG_PATH + ".old")
    except OSError:
        pass

_logf = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
sys.stdout = _logf
sys.stderr = _logf
try:
    import faulthandler
    faulthandler.enable(file=_logf)
except Exception:
    pass


def stage(msg):
    print("[papelvivo %s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


PORT = 8771
URL = "http://127.0.0.1:%d" % PORT
PROFILE = os.path.join(BASE, "app-profile")


def servidor_ativo():
    try:
        with urllib.request.urlopen(URL + "/api/ping", timeout=1.5) as r:
            d = json.loads(r.read().decode("utf-8"))
            return bool(d.get("ok"))
    except Exception:
        return False


def find_chrome():
    cand = [
        shutil.which("chrome"),
        shutil.which("chrome.exe"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     r"Google\Chrome\Application\chrome.exe"),
    ]
    for c in cand:
        if c and os.path.exists(c):
            return c
    return None


def abrir_janela():
    chrome = find_chrome()
    if not chrome or "--browser" in sys.argv:
        webbrowser.open(URL)
        return None
    os.makedirs(PROFILE, exist_ok=True)
    return subprocess.Popen([
        chrome, "--app=" + URL,
        "--user-data-dir=" + PROFILE,
        "--window-size=1520,940",
        "--no-first-run", "--disable-extensions",
    ])


def adquirir_trava():
    """Trava de instancia unica em dados/instancia.lock.

    Diferente do ping em /api/ping (que falhava quando o servidor
    estava ocupado e deixava subir um segundo servidor na mesma
    porta), a trava nao depende de resposta: enquanto o processo
    dono estiver vivo, nenhum outro run.py vira servidor. O Windows
    libera a trava sozinho quando o dono morre, ate se for encerrado
    a forca. O arquivo nao guarda PID.
    """
    if os.name != "nt":
        return True
    if BASE not in sys.path:
        sys.path.insert(0, BASE)
    from app.config import carregar
    from app.instancia import adquirir, caminho_padrao
    return adquirir(caminho_padrao(carregar()["dados_dir"]))


def _chrome_do_perfil_vivo():
    """True se algum chrome.exe roda com o perfil do app; False se
    nenhum; None se nao deu para verificar (F6).

    A vigia antiga olhava so o processo lancado e decidia "fechou"
    vs. "o Chrome repassou a janela" por um relogio de 20 s: com a
    maquina carregada, um repasse lento desligava o app com a janela
    aberta. Olhar o PERFIL inteiro nao tem esse furo: enquanto
    existir janela do app (em qualquer processo do perfil), o app
    esta aberto.
    """
    if os.name != "nt":
        return None
    ps = ("@(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" "
          "| Where-Object { $_.CommandLine -like '*app-profile*' }).Count")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=10,
        )
        return int((r.stdout or "0").strip() or 0) > 0
    except Exception:
        return None


if __name__ == "__main__":
    try:
        stage("run.py iniciou; base=" + BASE)
        if not adquirir_trava():
            stage("outra instancia ja e a dona; abrindo apenas a janela")
            abrir_janela()
            sys.exit(0)
        stage("trava de instancia adquirida")

        sys.path.insert(0, BASE)
        from app.server import FILA, desligar_tudo, main as server_main  # noqa: E402
        atexit.register(FILA.motor.desligar)
        stage("app.server importado")

        if "--browser" in sys.argv:
            threading.Timer(1.2, abrir_janela).start()
            server_main(PORT)
        else:
            t = threading.Thread(target=server_main, args=(PORT,), daemon=True)
            t.start()
            stage("servidor iniciado em thread")
            time.sleep(0.8)
            proc = abrir_janela()
            janela_app = proc is not None  # False: navegador padrao (F22)
            lancado_em = time.time()
            stage("janela do app lancada; vigiando a janela")
            perfil_falhas = 0
            while t.is_alive():
                if not janela_app:
                    # Sem janela propria para vigiar: quem encerra e
                    # o vigia de heartbeat do servidor.
                    time.sleep(2)
                    continue
                if proc is not None and proc.poll() is None:
                    pass  # processo lancado vivo: janela aberta
                elif time.time() - lancado_em <= 20:
                    pass  # carencia da abertura (Chrome subindo/repassando)
                else:
                    vivo = _chrome_do_perfil_vivo()
                    if vivo is True:
                        if proc is not None:
                            stage("janela vive no processo do perfil; "
                                  "vigiando o perfil")
                            proc = None
                        perfil_falhas = 0
                    elif vivo is False:
                        perfil_falhas += 1
                        if perfil_falhas >= 2:
                            stage("janela fechada; desligando servidor e motor")
                            desligar_tudo()
                            break
                    elif proc is not None:
                        # Sem como verificar o perfil, vale a regra
                        # antiga: processo lancado morreu apos a
                        # carencia = janela fechada.
                        stage("janela fechada; desligando servidor e motor")
                        desligar_tudo()
                        break
                time.sleep(2)
            t.join(timeout=15)
            stage("servidor encerrado; saindo")
    except KeyboardInterrupt:
        stage("encerrado pelo usuario")
    except Exception:
        stage("ERRO FATAL:\n" + traceback.format_exc())
        raise
