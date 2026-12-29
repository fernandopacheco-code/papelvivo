# -*- coding: utf-8 -*-
"""Gerenciador do motor (ComfyUI).

Responsavel por:
  - conferir as pecas obrigatorias antes de subir;
  - subir o ComfyUI oculto com:
      * --preview-method latent2rgb (previas ao vivo),
      * --reserve-vram para evitar OOM no VAEDecode e preservar folga para
        a area de trabalho do Windows (V2/V4),
      * PYTORCH_CUDA_ALLOC_CONF / PYTORCH_HIP_ALLOC_CONF=expandable_segments:True
        eliminando fragmentacao de ~1.16 GiB na RX 7600,
      * prioridade reduzida e limite de threads para manter o PC usavel;
  - ler o log mais recente mesmo quando o motor foi adotado de outra janela;
  - durante uma geracao ativa, NUNCA declarar queda (o HTTP do motor
    demora sob decode de CPU e a geracao segue saudavel pelo
    WebSocket); fora de geracao, exigir 3 falhas seguidas de
    /system_stats, e curar sozinho se o motor voltar a responder
    (correcao F2 da engenharia reversa de 28/12/2026).
"""
import ctypes
import glob
import json
import os
import subprocess
import time
import urllib.request

from . import workflow as wf_mod

ESTADOS = ("desligado", "esquentando", "pronto", "erro")

_BELOW_NORMAL = 0x00004000
_IDLE = 0x00000040
_NO_WINDOW = 0x08000000
_NEW_GROUP = 0x00000200


def _definir_prioridade_pid(pid, modo_leve):
    if os.name != "nt" or not pid:
        return
    try:
        PROCESS_SET_INFORMATION = 0x0200
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, int(pid))
        if h:
            classe = _IDLE if modo_leve else _BELOW_NORMAL
            ctypes.windll.kernel32.SetPriorityClass(h, classe)
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        pass


class Motor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.estado = "desligado"
        self.mensagem = "Motor desligado."
        self.erro = None
        self.log_trecho = ""
        self.log_path = None
        self.proc = None
        self.adotado = False
        self.iniciado_em = None
        self.ultima_linha = ""
        self.telemetria = {}
        self._ultimo_check = 0.0
        self._falhas_check = 0
        # F2: a Fila liga isto enquanto uma cena esta gerando; com
        # geracao ativa o verificar_vivo nao declara queda.
        self.geracao_ativa = False

    @property
    def comfy_dir(self):
        return self.cfg["comfy_dir"]

    def _python(self):
        return os.path.join(self.comfy_dir, "python_embeded", "python.exe")

    def _main_py(self):
        return os.path.join(self.comfy_dir, "ComfyUI", "main.py")

    def url(self):
        return "http://127.0.0.1:%d" % self.cfg["comfy_port"]

    def ws_url(self):
        return "ws://127.0.0.1:%d/ws" % self.cfg["comfy_port"]

    # ---------- verificacoes ----------
    def pecas_faltando(self):
        faltam = []
        if not os.path.isdir(self.comfy_dir):
            faltam.append("a pasta do motor (%s)" % self.comfy_dir)
            return faltam
        if not os.path.exists(self._python()):
            faltam.append("o Python do motor (python_embeded)")
        if not os.path.exists(self._main_py()):
            faltam.append("o programa do motor (ComfyUI\\main.py)")
        ck = os.path.join(self.comfy_dir, "ComfyUI", "models", "checkpoints",
                          wf_mod.CHECKPOINT)
        if not os.path.exists(ck):
            faltam.append("o modelo de video (%s)" % wf_mod.CHECKPOINT)
        tx = os.path.join(self.comfy_dir, "ComfyUI", "models", "text_encoders",
                          wf_mod.CLIP)
        if not os.path.exists(tx):
            faltam.append("o modelo de texto (%s)" % wf_mod.CLIP)
        return faltam

    def consultar_stats(self, timeout=3.0):
        try:
            req = urllib.request.Request(self.url() + "/system_stats")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status != 200:
                    return None
                dados = json.loads(r.read().decode("utf-8", errors="replace"))
                self.telemetria = self._resumir_telemetria(dados)
                self._falhas_check = 0
                return dados
        except Exception:
            return None

    def _resumir_telemetria(self, dados):
        sys_info = dados.get("system") or {}
        devs = dados.get("devices") or []
        gpu = devs[0] if devs else {}
        ram_total = sys_info.get("ram_total") or 0
        ram_free = sys_info.get("ram_free") or 0
        vram_total = gpu.get("vram_total") or 0
        vram_free = gpu.get("vram_free") or 0
        return {
            "gpu_nome": (gpu.get("name") or "").split(":")[0].strip(),
            "vram_total_mb": int(vram_total // (1024 * 1024)) if vram_total else 0,
            "vram_usada_mb": int((vram_total - vram_free) // (1024 * 1024)) if vram_total else 0,
            "ram_total_mb": int(ram_total // (1024 * 1024)) if ram_total else 0,
            "ram_usada_mb": int((ram_total - ram_free) // (1024 * 1024)) if ram_total else 0,
        }

    def saudavel(self):
        return self.consultar_stats(timeout=3.5) is not None

    # ---------- log ----------
    def _novo_log(self):
        os.makedirs(self.cfg["logs_dir"], exist_ok=True)
        nome = "motor-%s.log" % time.strftime("%Y%m%d-%H%M%S")
        self.log_path = os.path.join(self.cfg["logs_dir"], nome)
        return open(self.log_path, "ab", buffering=0)

    def _log_mais_recente(self):
        if self.log_path and os.path.exists(self.log_path):
            return self.log_path
        logs_dir = self.cfg.get("logs_dir")
        if not logs_dir or not os.path.isdir(logs_dir):
            return None
        cands = glob.glob(os.path.join(logs_dir, "motor-*.log"))
        if not cands:
            return None
        cands.sort(key=os.path.getmtime, reverse=True)
        return cands[0]

    def ler_log(self, max_linhas=60):
        caminho = self._log_mais_recente()
        if not caminho or not os.path.exists(caminho):
            return ""
        try:
            with open(caminho, "rb") as f:
                f.seek(0, os.SEEK_END)
                tamanho = f.tell()
                f.seek(max(0, tamanho - 65536))
                bruto = f.read().decode("utf-8", errors="replace")
        except Exception:
            return ""
        linhas = [l for l in bruto.splitlines() if l.strip()]
        return "\n".join(linhas[-max_linhas:])

    def _atualizar_ultima_linha(self):
        trecho = self.ler_log(3)
        if trecho:
            self.ultima_linha = trecho.splitlines()[-1][:160]

    # ---------- modo leve / encerramento ----------
    def aplicar_modo_leve(self, modo_leve):
        self.cfg["modo_leve"] = bool(modo_leve)
        if self.proc and self.proc.poll() is None:
            _definir_prioridade_pid(self.proc.pid, bool(modo_leve))

    def _pids_ouvindo(self):
        """PIDs escutando a porta do motor (netstat), em qualquer
        endereco (127.0.0.1, 0.0.0.0 ou [::]). Lista vazia se o
        netstat falhar ou ninguem estiver ouvindo."""
        if os.name != "nt":
            return []
        try:
            saida = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True, text=True, timeout=10,
            ).stdout or ""
        except Exception:
            return []
        sufixo = ":%d" % self.cfg["comfy_port"]
        pids = set()
        for linha in saida.splitlines():
            partes = linha.split()
            if len(partes) >= 5 and partes[1].endswith(sufixo) \
                    and partes[3].upper() == "LISTENING":
                try:
                    pids.add(int(partes[4]))
                except ValueError:
                    pass
        pids.discard(os.getpid())
        return sorted(pids)

    def _cmdline_do_pid(self, pid):
        """Linha de comando de um processo (PowerShell/CIM) ou None."""
        if os.name != "nt":
            return None
        ps = ("(Get-CimInstance Win32_Process -Filter 'ProcessId=%d')"
              ".CommandLine" % int(pid))
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, timeout=10,
            )
            return (r.stdout or "").strip() or None
        except Exception:
            return None

    def _matar_quem_escuta(self):
        """Encerra quem estiver escutando a porta do motor e devolve
        quantos processos foram alvo do taskkill (F4: nada de falhar
        em silencio; quem chama confere o resultado pela porta)."""
        mortos = 0
        for pid in self._pids_ouvindo():
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                               capture_output=True, timeout=10)
                mortos += 1
            except Exception:
                pass
        return mortos

    def desligar(self):
        """Encerra o motor por completo: o processo iniciado pelo
        PapelVivo e, se houver, o motor adotado que escuta a porta.

        F4: a varredura do adotado NAO depende mais de o motor
        responder ao /system_stats (sob carga ele demora e a
        varredura antiga nem rodava); depois de matar, confere se a
        porta calou — se nao calou, o estado e ERRO visivel, nunca
        um "desligado" mentiroso.
        """
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
        self._matar_quem_escuta()
        # Conferencia no nivel do processo (nao do HTTP, que sob
        # carga demora e mentiria): ninguem pode restar ouvindo.
        restou = False
        for _ in range(3):
            if not self._pids_ouvindo():
                restou = False
                break
            restou = True
            time.sleep(0.7)
        self.adotado = False
        if restou:
            self.estado = "erro"
            self.erro = ("Nao consegui encerrar o motor: ainda ha um "
                         "processo ouvindo na porta %d. Feche a janela "
                         "do ComfyUI manualmente e avise o Jarvis."
                         % self.cfg["comfy_port"])
            self.mensagem = self.erro
        else:
            self.estado = "desligado"
            self.mensagem = "Motor desligado."
            self.erro = None

    # ---------- ciclo de vida ----------
    def garantir(self, progresso=None):
        """Garante o motor pronto. Retorna (ok, mensagem)."""
        if self.saudavel():
            if self.proc is None:
                # F3: motor ADOTADO so entra se a linha de comando
                # dele for verificavel e tiver a protecao --cpu-vae.
                # Um ComfyUI aberto na mao sem o flag gera com o
                # decode na GPU: foi o que estourou os 8 GB de VRAM
                # e congelou o Windows em 28/12.
                pids = self._pids_ouvindo()
                cmdline = self._cmdline_do_pid(pids[0]) if pids else None
                if not cmdline or "--cpu-vae" not in cmdline:
                    self.estado = "erro"
                    self.erro = (
                        "Ha um ComfyUI aberto na porta %d que nao foi "
                        "ligado pelo PapelVivo e nao tem a protecao "
                        "de memoria (--cpu-vae). Gerar por ele pode "
                        "travar o PC. Feche essa janela do ComfyUI e "
                        "clique em Ligar motor: o PapelVivo sobe o "
                        "dele, protegido." % self.cfg["comfy_port"])
                    self.mensagem = self.erro
                    return False, self.erro
                self.adotado = True
            self.estado = "pronto"
            self.mensagem = "Motor pronto."
            self.erro = None
            return True, self.mensagem
        if self.estado == "esquentando" and self.proc and self.proc.poll() is None:
            return self._esperar(progresso)
        faltam = self.pecas_faltando()
        if faltam:
            self.estado = "erro"
            self.erro = ("Falta uma peca do motor no seu computador: "
                         + "; ".join(faltam) + ". Nada foi apagado pelo "
                         "PapelVivo; avise o Jarvis com esta mensagem.")
            self.mensagem = self.erro
            return False, self.erro
        return self._subir(progresso)

    def _subir(self, progresso=None):
        self.estado = "esquentando"
        self.erro = None
        self.adotado = False
        self._falhas_check = 0
        self.iniciado_em = time.time()
        self.mensagem = "Esquentando o motor..."
        modo_leve = bool(self.cfg.get("modo_leve"))
        reserva_vram = "1.2" if modo_leve else "1.0"
        logf = self._novo_log()
        cab = ("\n===== PapelVivo ligando o motor em %s (modo_leve=%s, reserve_vram=%s) =====\n"
               % (time.strftime("%Y-%m-%d %H:%M:%S"), modo_leve, reserva_vram)).encode()
        logf.write(cab)
        cmd = [
            self._python(), "-s", self._main_py(),
            "--windows-standalone-build",
            "--port", str(self.cfg["comfy_port"]),
            "--preview-method", "latent2rgb",
            "--reserve-vram", reserva_vram,
        ]
        if self.cfg.get("vae_cpu", True):
            # NESTA MAQUINA (RX 7600 8 GB) o decode do VAE roda na CPU:
            # na GPU ele estourou a VRAM e congelou o Windows inteiro
            # (Fernando teve que desligar na tomada, 28/12). CPU nao
            # disputa a placa nem a area de trabalho. So mudar com a
            # decodificacao em GPU provada segura nesta maquina.
            cmd.append("--cpu-vae")
        if self.cfg.get("receita_padrao") == "destilada":
            # So com o modelo destilado fp8 (pequeno, ~2,6 GB): ele fica
            # residente e as cenas seguintes nao pagam recarga. Com o
            # modelo bf16 atual, --highvram seria armadilha de estouro.
            cmd.append("--highvram")
        env = dict(os.environ)
        threads = "2" if modo_leve else "4"
        env.setdefault("OMP_NUM_THREADS", threads)
        env.setdefault("MKL_NUM_THREADS", threads)
        env.setdefault("TORCH_NUM_THREADS", threads)
        env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        env.setdefault("PYTORCH_HIP_ALLOC_CONF", "expandable_segments:True")
        kwargs = dict(cwd=self.comfy_dir, stdout=logf,
                      stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                      env=env)
        if os.name == "nt":
            prio = _IDLE if modo_leve else _BELOW_NORMAL
            kwargs["creationflags"] = _NEW_GROUP | _NO_WINDOW | prio
        try:
            self.proc = subprocess.Popen(cmd, **kwargs)
        except Exception as e:
            self.estado = "erro"
            self.erro = "Nao consegui nem chamar o motor: %s" % e
            self.mensagem = self.erro
            return False, self.erro
        finally:
            try:
                logf.close()
            except Exception:
                pass
        return self._esperar(progresso)

    def _esperar(self, progresso=None):
        limite = self.cfg["motor_timeout_s"]
        while time.time() - self.iniciado_em < limite:
            if self.saudavel():
                self.estado = "pronto"
                self.mensagem = "Motor pronto."
                return True, self.mensagem
            if self.proc is not None and self.proc.poll() is not None:
                self.estado = "erro"
                self.log_trecho = self.ler_log(40)
                self.erro = self._explicar_saida()
                self.mensagem = self.erro
                return False, self.erro
            self._atualizar_ultima_linha()
            if progresso:
                decorrido = int(time.time() - self.iniciado_em)
                progresso("Esquentando o motor... %d min %02d s"
                          % (decorrido // 60, decorrido % 60))
            time.sleep(2)
        self.estado = "erro"
        self.log_trecho = self.ler_log(40)
        self.erro = ("O motor demorou demais para acordar (mais de %d "
                     "minutos) e nao respondeu. O trecho final do "
                     "registro esta nos detalhes; avise o Jarvis."
                     % (limite // 60))
        self.mensagem = self.erro
        return False, self.erro

    def _explicar_saida(self):
        trecho = (self.log_trecho or "").lower()
        base = ("O motor abriu e fechou sozinho antes de ficar pronto. "
                "Isso NAO e erro seu e nenhuma cena foi perdida.")
        if "out of memory" in trecho or "hiperroroutofmemory" in trecho:
            return base + (" A placa de video ficou sem memoria. Feche "
                           "jogos e outros programas pesados e tente de novo.")
        if "no such file" in trecho or "filenotfounderror" in trecho:
            return base + (" Um arquivo que o motor procura nao esta no "
                           "lugar. O detalhe tecnico esta logo abaixo; "
                           "avise o Jarvis com ele.")
        if "address already in use" in trecho or "only one usage" in trecho:
            return base + (" A porta do motor ja esta ocupada por outra "
                           "copia dele aberta. Feche a outra janela do "
                           "ComfyUI, se houver, e tente de novo.")
        if "modulenotfounderror" in trecho or "importerror" in trecho:
            return base + (" Falta uma biblioteca dentro do motor. O "
                           "detalhe tecnico esta logo abaixo; avise o Jarvis.")
        return base + (" O motivo esta no trecho tecnico logo abaixo; "
                       "avise o Jarvis com ele.")

    def progresso_atual(self):
        """Fallback: ultima porcentagem vista no log mais recente."""
        trecho = self.ler_log(6)
        pct = None
        for token in trecho.replace("\r", "\n").split():
            if token.endswith("%") and token[:-1].replace(".", "").isdigit():
                try:
                    pct = float(token[:-1])
                except ValueError:
                    pass
        return pct

    def verificar_vivo(self):
        """Detecta queda do motor sem falsos positivos.

        F2: com geracao ativa, o HTTP do motor demora sob o decode
        de CPU e a geracao segue saudavel pelo WebSocket — declarar
        queda ai era o banner falso "motor caiu". Entao: gerando,
        nunca marca erro; e um erro de "parou de responder" se cura
        sozinho quando o motor volta a responder.
        """
        agora = time.time()
        if agora - self._ultimo_check < 4.0:
            return
        self._ultimo_check = agora
        if self.proc is not None and self.proc.poll() is not None:
            if self.estado in ("pronto", "esquentando"):
                self.estado = "erro"
                self.log_trecho = self.ler_log(40)
                self.erro = self._explicar_saida()
                self.mensagem = "O motor caiu inesperadamente."
            return
        if self.geracao_ativa:
            self._falhas_check = 0
            return
        if self.estado == "pronto":
            if self.consultar_stats(timeout=3.5) is None:
                self._falhas_check += 1
                if self._falhas_check >= 3:
                    self.estado = "erro"
                    self.log_trecho = self.ler_log(40)
                    self.erro = "O motor parou de responder."
                    self.mensagem = self.erro
        elif self.estado == "erro" and \
                self.erro == "O motor parou de responder.":
            if self.consultar_stats(timeout=3.5) is not None:
                self.estado = "pronto"
                self.erro = None
                self.mensagem = "Motor pronto."
                self._falhas_check = 0

    def status(self):
        self.verificar_vivo()
        return {
            "estado": self.estado,
            "mensagem": self.mensagem,
            "erro": self.erro,
            "log_trecho": self.log_trecho if self.estado == "erro" else "",
            "ultima_linha": self.ultima_linha,
            "telemetria": self.telemetria,
            "adotado": self.adotado,
            "decorrido_s": (int(time.time() - self.iniciado_em)
                            if self.iniciado_em and self.estado == "esquentando"
                            else 0),
        }
