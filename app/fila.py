# -*- coding: utf-8 -*-
"""Fila de animacao do PapelVivo.

Um unico trabalhador por vez (a GPU gera uma cena de cada vez).
Blindagem contra erros transitorios de I/O no Windows (WinError 5 /
WinError 32 ao gravar estado.json):
  - escrita protegida por lock dedicado com retry/backoff e fallback
    seguro sem derrubar a thread trabalhadora;
  - falha de gravacao de estado e reportada separadamente (erro_estado),
    nunca disfarçada como "motor caiu".
"""
import json
import os
import random
import shutil
import threading
import time

from . import biblioteca, config as cfg_mod, estilos as estilos_mod, pos, workflow as wf_mod, workflow_wan as wf_wan_mod
from .comfy import Cliente, ErroComfy
from .motor import Motor

FASES = {
    "preparando": "Preparando a cena",
    "motor": "Esquentando o motor",
    "gerando": "Gerando o movimento",
    "acabamento": "Aplicando acabamento",
    "conferindo": "Conferindo o video",
}


class Fila:
    def __init__(self, cfg):
        self.cfg = cfg
        self.motor = Motor(cfg)
        self.lock = threading.RLock()
        self._io_lock = threading.Lock()
        self.erro_estado = None
        self.estado = self._carregar()
        self.fila = []
        self.atual = None
        self.cancelar_pedido = False
        self.pausada = False
        self._preview_bytes = None
        self._preview_mime = "image/jpeg"
        self._preview_seq = 0
        self._descobrir_cache = None
        self._descobrir_ts = 0.0
        self._acordar = threading.Event()
        self._limpar_tmps_antigos()
        self._retomar()
        self._thread = threading.Thread(target=self._trabalhar, daemon=True)
        self._thread.start()

    # ---------- persistencia resiliente ----------
    def _limpar_tmps_antigos(self):
        pasta = os.path.dirname(self.cfg["estado_path"])
        base = os.path.basename(self.cfg["estado_path"])
        if not os.path.isdir(pasta):
            return
        try:
            for nome in os.listdir(pasta):
                if nome.startswith(base + ".") and nome.endswith(".tmp"):
                    try:
                        os.remove(os.path.join(pasta, nome))
                    except OSError:
                        pass
        except OSError:
            pass

    def _carregar(self):
        caminho = self.cfg["estado_path"]
        try:
            with open(caminho, encoding="utf-8") as f:
                dados = json.load(f)
                return dados if isinstance(dados, dict) else {}
        except Exception:
            return {}

    def _salvar(self):
        """Grava estado.json com retry contra WinError 5/32 e fallback seguro.

        Nunca levanta excecao fatal para a fila: se o Windows/antivirus
        segurar o arquivo, tenta novamente com backoff e, em ultimo caso,
        atualiza o arquivo aberto em modo r+/w mantendo o estado vivo.
        """
        with self._io_lock:
            caminho = self.cfg["estado_path"]
            os.makedirs(os.path.dirname(caminho), exist_ok=True)
            with self.lock:
                payload = json.dumps(self.estado, ensure_ascii=False, indent=1)
            tmp = "%s.%d.tmp" % (caminho, threading.get_ident())
            ultimo_erro = None
            for tentativa in range(6):
                try:
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(payload)
                        f.flush()
                    os.replace(tmp, caminho)
                    self.erro_estado = None
                    return True
                except PermissionError as e:
                    ultimo_erro = e
                    time.sleep(0.03 * (2 ** tentativa))
                except OSError as e:
                    ultimo_erro = e
                    time.sleep(0.03 * (2 ** tentativa))
            # Fallback: escrita direta no destino (nao exige rename sobre arquivo aberto)
            try:
                with open(caminho, "w", encoding="utf-8") as f:
                    f.write(payload)
                    f.flush()
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                self.erro_estado = None
                return True
            except Exception as e2:
                ultimo_erro = e2
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            self.erro_estado = "Falha temporaria ao salvar estado.json: %s" % ultimo_erro
            return False

    # ---------- persistencia da fila (lista ordenada de jobs) ----------
    def _fila_path(self):
        return os.path.join(os.path.dirname(self.cfg["estado_path"]),
                            "fila.json")

    def _salvar_fila(self):
        """Grava a fila como lista ORDENADA de jobs (estrutural da
        engenharia reversa): no proximo boot a ordem executada e a
        ordem que o usuario montou, sem depender das marcas."""
        try:
            caminho = self._fila_path()
            os.makedirs(os.path.dirname(caminho), exist_ok=True)
            with self.lock:
                jobs = [dict(j) for j in self.fila]
            tmp = caminho + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(jobs, f, ensure_ascii=False)
            os.replace(tmp, caminho)
        except Exception:
            pass

    def _carregar_fila_salva(self):
        try:
            with open(self._fila_path(), encoding="utf-8") as f:
                jobs = json.load(f)
            return jobs if isinstance(jobs, list) else []
        except Exception:
            return []

    def _retomar(self):
        mudou = False
        for cenas in self.estado.values():
            if not isinstance(cenas, dict):
                continue
            for cena in cenas.values():
                if not isinstance(cena, dict):
                    continue
                if cena.get("status") in ("animando", "acabamento", "cancelando"):
                    cena["status"] = "erro"
                    cena["erro"] = ("Foi interrompida porque o app fechou "
                                    "no meio. E so animar de novo.")
                    cena["fase"] = None
                    mudou = True
        try:
            historias = biblioteca.descobrir(
                self.cfg["biblioteca_dir"], incluir_arquivadas=False)
        except Exception:
            historias = []
        validas = {}
        for h in historias:
            for cena in h["cenas"]:
                validas[(h["id"], cena["numero"])] = True

        def marca_na_fila(hid, numero):
            st = self.estado.get(hid, {}).get(numero) or {}
            return st.get("status") == "na_fila"

        # 1) Fonte primaria: a lista ordenada salva em fila.json.
        reconstruidos = []
        vistos = set()
        for job in self._carregar_fila_salva():
            chave = (job.get("historia"), job.get("numero"))
            if chave in validas and chave not in vistos \
                    and marca_na_fila(*chave):
                reconstruidos.append({"historia": chave[0],
                                      "numero": chave[1],
                                      "seed": job.get("seed")})
                vistos.add(chave)
        # 2) Fallback (sem fila.json util): as marcas "na_fila",
        #    ordenadas pelo carimbo de enfileiramento (F15).
        if not reconstruidos:
            marcadas = []
            for h in historias:
                for cena in h["cenas"]:
                    st = self.estado.get(h["id"], {}).get(cena["numero"]) or {}
                    if st.get("status") == "na_fila":
                        marcadas.append((st.get("quando") or "",
                                         h["id"], cena["numero"]))
            marcadas.sort(key=lambda t: t[0])
            for _q, hid, numero in marcadas:
                reconstruidos.append({"historia": hid, "numero": numero,
                                      "seed": None})
                vistos.add((hid, numero))
        self.fila = reconstruidos
        # F16: marca "na_fila" que nao virou job (historia arquivada,
        # removida ou cena fora da biblioteca) nao fica orfa no
        # estado: volta a "nova" em vez de ressuscitar num boot futuro.
        for hid, cenas in self.estado.items():
            if not isinstance(cenas, dict):
                continue
            for numero, cena in cenas.items():
                if isinstance(cena, dict) \
                        and cena.get("status") == "na_fila" \
                        and (hid, numero) not in vistos:
                    cena["status"] = "nova"
                    cena["fase"] = None
                    cena["fase_texto"] = None
                    cena["etapa_nome"] = None
                    mudou = True
        if mudou:
            self._salvar()
        self._salvar_fila()
        if self.fila:
            self._acordar.set()

    def _marcar(self, historia, numero, salvar=True, **campos):
        with self.lock:
            cena = self.estado.setdefault(historia, {}).setdefault(numero, {})
            cena.update(campos)
            cena["quando"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if salvar:
            self._salvar()

    def estado_cena(self, historia, numero):
        with self.lock:
            return dict(self.estado.get(historia, {}).get(numero)
                        or {"status": "nova"})

    # ---------- previa ao vivo ----------
    def _definir_preview(self, img_bytes, mime="image/jpeg"):
        with self.lock:
            self._preview_bytes = img_bytes
            self._preview_mime = mime
            self._preview_seq += 1

    def _limpar_preview(self):
        with self.lock:
            self._preview_bytes = None
            self._preview_seq += 1

    def obter_preview(self):
        with self.lock:
            return self._preview_bytes, self._preview_mime, self._preview_seq

    # ---------- controles da fila ----------
    def animar(self, historia_id, numero, seed=None):
        with self.lock:
            for job in self.fila:
                if job["historia"] == historia_id and job["numero"] == numero:
                    return False
            if self.atual and self.atual["historia"] == historia_id \
                    and self.atual["numero"] == numero:
                return False
            self.fila.append({
                "historia": historia_id,
                "numero": numero,
                "seed": seed,
            })
            self._salvar_fila()
            self._marcar(
                historia_id, numero,
                status="na_fila", erro=None, tecnico=None,
                progresso=None, passo=None, total_passos=None,
                eta_s=None, etapa_nome="Na fila, esperando a vez",
                fase_texto="Na fila, esperando a vez",
            )
        self._acordar.set()
        return True

    def animar_historia(self, historia_id):
        h = biblioteca.achar(historia_id,
                             biblioteca_dir=self.cfg["biblioteca_dir"])
        if not h:
            return 0
        total = 0
        for cena in h["cenas"]:
            st = self.estado_cena(historia_id, cena["numero"]).get("status")
            if st in ("pronta", "revisao"):
                # "revisao" espera a decisao do Fernando no portao
                # de qualidade; nao reenfileirar por cima.
                continue
            if self.animar(historia_id, cena["numero"]):
                total += 1
        return total

    def animar_tudo(self):
        """Enfileira todas as cenas pendentes de todas as historias ativas."""
        historias = biblioteca.descobrir(
            self.cfg["biblioteca_dir"], incluir_arquivadas=False
        )
        total_cenas = 0
        historias_afetadas = 0
        for h in historias:
            n = 0
            for cena in h["cenas"]:
                st = self.estado_cena(h["id"], cena["numero"]).get("status")
                if st in ("pronta", "revisao"):
                    continue
                if self.animar(h["id"], cena["numero"]):
                    n += 1
            if n > 0:
                total_cenas += n
                historias_afetadas += 1
        return total_cenas, historias_afetadas

    def pausar(self):
        with self.lock:
            self.pausada = True

    def retomar(self):
        with self.lock:
            self.pausada = False
        self._acordar.set()

    def aplicar_modo_leve(self, ativado):
        self.cfg["modo_leve"] = bool(ativado)
        self.motor.aplicar_modo_leve(bool(ativado))
        try:
            cfg_mod.salvar_preferencias({"modo_leve": bool(ativado)})
        except Exception:
            pass

    def aplicar_receita_padrao(self, receita_id):
        rec = estilos_mod.obter_receita(receita_id)
        self.cfg["receita_padrao"] = rec["id"]
        try:
            cfg_mod.salvar_preferencias({"receita_padrao": rec["id"]})
        except Exception:
            pass

    def cancelar(self):
        with self.lock:
            for job in self.fila:
                self._marcar(job["historia"], job["numero"], salvar=False,
                             status="nova", erro=None, fase=None, progresso=None,
                             passo=None, total_passos=None, eta_s=None,
                             fase_texto=None, etapa_nome=None)
            self.fila = []
            self._salvar_fila()
            if self.atual:
                self.cancelar_pedido = True
                self._marcar(self.atual["historia"], self.atual["numero"],
                             salvar=False, status="cancelando",
                             fase_texto="Parando a geracao assim que o passo atual terminar...")
        self._salvar()
        try:
            Cliente(self.motor.url()).interromper()
        except Exception:
            pass

    def remover_historia(self, historia_id):
        """Remove a historia da biblioteca (preserva os videos ja prontos)."""
        with self.lock:
            if self.atual and self.atual["historia"] == historia_id:
                return False, "Pare a animacao atual desta historia antes de remove-la."
            self.fila = [j for j in self.fila if j["historia"] != historia_id]
            self._salvar_fila()
            ok, msg = biblioteca.remover_historia(
                self.cfg["biblioteca_dir"], historia_id,
                thumbs_dir=self.cfg.get("thumbs_dir"),
            )
            if ok and historia_id in self.estado:
                del self.estado[historia_id]
                self._salvar()
            return ok, msg

    def apagar_animacao(self, historia_id, numero):
        """Remove o MP4 final e o bruto da cena, voltando para 'nova'."""
        with self.lock:
            if self.atual and self.atual["historia"] == historia_id \
                    and self.atual["numero"] == numero:
                return False, "Pare a animacao atual antes de apagar."
            self.fila = [j for j in self.fila
                         if not (j["historia"] == historia_id and j["numero"] == numero)]
            self._salvar_fila()
            st = self.estado_cena(historia_id, numero)
            candidatos = [
                st.get("saida"),
                os.path.join(self.cfg["saida_dir"], "%s-cena-%s.mp4" % (historia_id, numero)),
                os.path.join(self.cfg["brutos_dir"], historia_id, "cena-%s-bruto.mp4" % numero),
            ]
            # Portao de qualidade: apagar a animacao apaga tambem o
            # historico de tentativas (videos guardados e quadros).
            for tent in st.get("tentativas") or []:
                if not isinstance(tent, dict):
                    continue
                if tent.get("video"):
                    candidatos.append(tent["video"])
                for quadro in tent.get("quadros") or []:
                    candidatos.append(quadro)
            for caminho in candidatos:
                if caminho and os.path.exists(caminho):
                    try:
                        os.remove(caminho)
                    except OSError as e:
                        return False, "Nao consegui apagar o arquivo: %s" % e
            self._marcar(
                historia_id, numero,
                status="nova", fase=None, fase_texto=None, etapa_nome=None,
                progresso=None, passo=None, total_passos=None, eta_s=None,
                erro=None, tecnico=None, saida=None, tentativas=[],
            )
            return True, "Animacao removida."

    def ajustar_e_reanimar(self, historia_id, numero, ajuste_texto,
                           modificadores=None):
        """Registra ajuste do usuario, muda a seed e reenfileira so esta cena."""
        h = biblioteca.achar(historia_id, biblioteca_dir=self.cfg["biblioteca_dir"])
        if not h:
            return False, "Historia nao encontrada."
        cena = next((c for c in h["cenas"] if c["numero"] == numero), None)
        if not cena:
            return False, "Cena nao encontrada."

        novo_prompt = biblioteca.montar_prompt_ajustado(
            cena["prompt"], ajuste_texto, modificadores
        )
        novo_mov = cena["movimento"] or ""
        if ajuste_texto and ajuste_texto.strip():
            nota = ajuste_texto.strip()
            if nota not in novo_mov:
                novo_mov = (novo_mov.rstrip(".") + ". Ajuste: " + nota).strip(". ")
        nova_seed = int(time.time() * 1000) % 2000000000
        biblioteca.salvar_comando(
            self.cfg["biblioteca_dir"], historia_id, numero,
            novo_mov, novo_prompt,
            ultimo_ajuste=ajuste_texto or ", ".join(modificadores or []),
            seed=nova_seed,
        )

        saida_atual = os.path.join(self.cfg["saida_dir"], "%s-cena-%s.mp4" % (historia_id, numero))
        if os.path.exists(saida_atual):
            hist_dir = os.path.join(self.cfg["brutos_dir"], historia_id, "historico")
            os.makedirs(hist_dir, exist_ok=True)
            bkp = os.path.join(
                hist_dir,
                "cena-%s-%s.mp4" % (numero, time.strftime("%Y%m%d-%H%M%S")),
            )
            try:
                shutil.copy2(saida_atual, bkp)
            except Exception:
                pass

        ok = self.animar(historia_id, numero, seed=nova_seed)
        return ok, ("Ajuste aplicado e cena na fila." if ok else "Cena ja esta na fila.")

    def juntar_historia(self, historia_id):
        """Junta todas as cenas prontas da historia num unico MP4."""
        h = biblioteca.achar(historia_id, biblioteca_dir=self.cfg["biblioteca_dir"])
        if not h:
            return False, "Historia nao encontrada.", None
        caminhos = []
        for c in h["cenas"]:
            st = self.estado_cena(historia_id, c["numero"])
            if st.get("status") == "pronta":
                arq = st.get("saida") or os.path.join(
                    self.cfg["saida_dir"], "%s-cena-%s.mp4" % (historia_id, c["numero"])
                )
                if os.path.exists(arq):
                    caminhos.append(arq)
        if len(caminhos) < 2:
            return False, "Precisa de pelo menos 2 cenas prontas para juntar.", None
        destino = os.path.join(self.cfg["saida_dir"], "%s-COMPLETO.mp4" % historia_id)
        try:
            pos.juntar_cenas(caminhos, destino)
            return True, "Video completo montado (%d cenas)." % len(caminhos), destino
        except pos.ErroPos as e:
            return False, str(e), None

    # ---------- portao de qualidade (tentativas e revisao) ----------
    @staticmethod
    def tentativa_aguardando(st):
        """A tentativa aguardando decisao de uma cena (ou None).

        Invariante: no maximo UMA tentativa aguardando por cena;
        registrar uma nova rebaixa a anterior para rejeitada.
        """
        for tent in reversed(st.get("tentativas") or []):
            if isinstance(tent, dict) and tent.get("veredito") == "aguardando":
                return tent
        return None

    def _registrar_tentativa(self, historia_id, numero, seed, video, k):
        """Registra a geracao concluida como tentativa da cena.

        Extrai os 3 quadros de amostra (inicio/meio/fim) para o
        julgamento rapido e guarda tudo no estado. Quem chama poe a
        cena em "revisao" no _marcar seguinte.
        """
        quadros = []
        try:
            pasta_q = os.path.join(self.cfg["thumbs_dir"], "tentativas",
                                   historia_id)
            quadros = pos.extrair_quadros(
                video, pasta_q, "cena-%s-t%d" % (numero, k))
        except Exception:
            quadros = []
        with self.lock:
            cena = self.estado.setdefault(historia_id, {}) \
                .setdefault(numero, {})
            lista = cena.setdefault("tentativas", [])
            for tent in lista:
                if isinstance(tent, dict) \
                        and tent.get("veredito") == "aguardando":
                    tent["veredito"] = "rejeitada"
            lista.append({
                "seed": seed,
                "quando": time.strftime("%Y-%m-%d %H:%M:%S"),
                "video": video,
                "quadros": quadros,
                "veredito": "aguardando",
            })
        self._salvar()

    def aprovar_cena(self, historia_id, numero):
        """Aprova a tentativa aguardando: so agora o video vai para
        a pasta de saida e a cena vira "pronta"."""
        numero = str(numero).zfill(2)
        with self.lock:
            st = self.estado_cena(historia_id, numero)
            tent = self.tentativa_aguardando(st)
            if not tent:
                return False, "Nenhuma tentativa aguardando revisao nesta cena."
            video = tent.get("video") or ""
            if not video or not os.path.exists(video):
                return False, "O video desta tentativa nao esta mais no disco."
            destino = os.path.join(
                self.cfg["saida_dir"],
                "%s-cena-%s.mp4" % (historia_id, numero))
            try:
                os.makedirs(self.cfg["saida_dir"], exist_ok=True)
                shutil.copy2(video, destino)
            except OSError as e:
                return False, "Nao consegui publicar o video: %s" % e
            tent["veredito"] = "aprovada"
            self._marcar(
                historia_id, numero,
                status="pronta", fase=None, progresso=100, eta_s=0,
                etapa_nome="Pronta", fase_texto="Pronta",
                saida=destino, erro=None, tecnico=None,
            )
            return True, "Cena aprovada: video publicado na pasta de videos."

    def rejeitar_cena(self, historia_id, numero):
        """Rejeita a tentativa aguardando (o video fica guardado no
        historico, nada e publicado). Sem video aprovado anterior, a
        cena volta para "nova"; se ja havia um aprovado, ela volta
        para "pronta" com o video antigo."""
        numero = str(numero).zfill(2)
        with self.lock:
            st = self.estado_cena(historia_id, numero)
            tent = self.tentativa_aguardando(st)
            if not tent:
                return False, "Nenhuma tentativa aguardando revisao nesta cena."
            tent["veredito"] = "rejeitada"
            saida = st.get("saida")
            if saida and os.path.exists(saida):
                self._marcar(
                    historia_id, numero,
                    status="pronta", fase=None, progresso=100, eta_s=0,
                    etapa_nome="Pronta", fase_texto="Pronta", erro=None,
                )
                return True, ("Tentativa rejeitada. Vale o video "
                              "aprovado anterior.")
            self._marcar(
                historia_id, numero,
                status="nova", fase=None, fase_texto=None, etapa_nome=None,
                progresso=None, passo=None, total_passos=None, eta_s=None,
                erro=None, tecnico=None,
            )
            return True, "Tentativa rejeitada. A cena voltou para nao animada."

    def nova_tentativa(self, historia_id, numero):
        """Pede outra geracao da mesma cena com seed nova.

        Pedir nova tentativa e a decisao sobre a aguardando: ela e
        marcada rejeitada e o historico fica guardado.
        """
        numero = str(numero).zfill(2)
        with self.lock:
            if self.atual and self.atual["historia"] == historia_id \
                    and self.atual["numero"] == numero:
                return False, "Esta cena esta gerando agora."
            for job in self.fila:
                if job["historia"] == historia_id \
                        and job["numero"] == numero:
                    return False, "Esta cena ja esta na fila."
            st = self.estado_cena(historia_id, numero)
            tent = self.tentativa_aguardando(st)
            if tent:
                tent["veredito"] = "rejeitada"
                self._salvar()
        seed = random.SystemRandom().randint(1, 2000000000)
        ok = self.animar(historia_id, numero, seed=seed)
        if ok:
            return True, "Nova tentativa na fila (seed %d)." % seed
        return False, "Nao consegui colocar a nova tentativa na fila."

    # ---------- trabalhador ----------
    def _trabalhar(self):
        while True:
            self._acordar.wait(1.0)
            self._acordar.clear()
            while True:
                with self.lock:
                    if self.pausada or not self.fila:
                        self.atual = None
                        break
                    self.atual = self.fila.pop(0)
                    self.cancelar_pedido = False
                self._salvar_fila()
                self._limpar_preview()
                try:
                    self._executar(self.atual)
                except Exception as e:
                    try:
                        self._marcar(
                            self.atual["historia"], self.atual["numero"],
                            status="erro", fase=None,
                            erro="Algo inesperado aconteceu: %s" % e,
                        )
                    except Exception:
                        pass
                with self.lock:
                    self.atual = None
                pausa = int(self.cfg.get("pausa_entre_cenas_s") or 0)
                if pausa > 0 and self.fila and not self.pausada:
                    time.sleep(min(pausa, 10))

    def _executar(self, job):
        cfg = self.cfg
        hid, numero = job["historia"], job["numero"]
        h = biblioteca.achar(hid, biblioteca_dir=cfg["biblioteca_dir"])
        cena = None
        if h:
            for c in h["cenas"]:
                if c["numero"] == numero:
                    cena = c
                    break
        if not cena:
            self._marcar(hid, numero, status="erro", fase=None,
                         erro="Nao achei esta cena na biblioteca.")
            return

        estilo = estilos_mod.obter(h.get("estilo"), cfg.get("estilos_dir"))
        # Receita EXPLICITA da historia vence sempre (inclusive
        # "rapida", que e uma receita LTX legitima e nao pode ser
        # confundida com ausencia de receita). Sem receita propria,
        # vale o padrao do estilo (papercraft -> wan-13b) e so entao
        # o padrao da config. Correcao do A/B (29/12): a versao
        # anterior trocava qualquer "rapida" salva pela receita do
        # estilo, o que tornava o LTX inacessivel por historia.
        receita_id = (h.get("receita") or estilo.get("receita_padrao")
                      or cfg.get("receita_padrao") or "rapida")
        receita = estilos_mod.obter_receita(receita_id)
        motor_wan = receita.get("motor") == "wan"
        frames = int(receita["frames"])

        self._marcar(hid, numero, status="animando", fase="motor",
                     progresso=0, passo=0, total_passos=receita["steps"],
                     eta_s=None, etapa_nome="Verificando motor",
                     fase_texto="Verificando motor...", erro=None, tecnico=None)

        def prog_motor(texto):
            self._marcar(hid, numero, salvar=False, fase_texto=texto,
                         etapa_nome="Esquentando o motor")

        ok, _msg = self.motor.garantir(progresso=prog_motor)
        if not ok:
            self._marcar(hid, numero, status="erro", fase=None,
                         erro=self.motor.erro,
                         tecnico=self.motor.log_trecho)
            return
        if self.cancelar_pedido:
            self._marcar(hid, numero, status="nova", fase=None, fase_texto=None)
            return

        cliente = Cliente(self.motor.url())
        seed_usada = None
        try:
            self._marcar(hid, numero, fase="preparando",
                         etapa_nome="Enviando imagem da cena",
                         fase_texto="Preparando imagem e roteiro...")
            origem = os.path.join(h["pasta"], cena["arquivo"])
            nome_input = cliente.enviar_imagem(origem)
            # Motor Wan (Fun InP): quadro final da cena. Convencao:
            # cena-<num>-fim.jpg ao lado da imagem da cena; sem ele,
            # a propria imagem da cena fecha o video (pose travada).
            nome_input_fim = None
            if motor_wan:
                nome_input_fim = nome_input
                for ext in (".jpg", ".png", ".jpeg", ".webp"):
                    cand = os.path.join(
                        h["pasta"], "cena-%s-fim%s" % (numero, ext))
                    if os.path.exists(cand):
                        nome_input_fim = cliente.enviar_imagem(cand)
                        break
            prefixo = "video/%s_cena-%s" % (hid, numero)
            seed = job.get("seed") or cena.get("seed") or 20261228
            seed_usada = seed
            if motor_wan:
                wf = wf_wan_mod.montar(
                    nome_input, cena["prompt"], prefixo,
                    seed=seed, estilo=estilo, receita=receita["id"],
                    imagem_fim=nome_input_fim,
                )
                problemas = wf_wan_mod.conferir(wf, receita=receita["id"])
            else:
                wf = wf_mod.montar(
                    nome_input, cena["prompt"], prefixo,
                    seed=seed, estilo=estilo, receita=receita["id"],
                )
                problemas = wf_mod.conferir(wf, receita=receita["id"])
            if problemas:
                raise ErroComfy("Conferencia interna reprovou o pedido: "
                                + "; ".join(problemas))
            prompt_id = cliente.enfileirar(wf)
            self._marcar(hid, numero, fase="gerando", progresso=0,
                         passo=0, total_passos=receita["steps"],
                         etapa_nome="Na fila do motor",
                         fase_texto="Iniciando geracao...")

            ultimo_save = [0.0]

            def prog(info):
                # Fonte unica de progresso: WebSocket primeiro; fallback de log
                # apenas se nenhum passo foi reportado ainda.
                passo = info.get("passo") or 0
                tot = info.get("total_passos") or receita["steps"]
                pct = info.get("progresso")
                if pct is None and passo == 0:
                    pct_log = self.motor.progresso_atual()
                    if pct_log is not None and pct_log < 100:
                        pct = pct_log
                if passo > 0 and tot > 0:
                    pct = round(min(95.0, (passo / tot) * 95.0), 1)
                segs = info.get("segundos", 0)
                eta = info.get("eta_s")
                etapa = info.get("etapa") or "Gerando movimento"
                if passo > 0:
                    txt = "%s · Passo %d de %d (%d min %02d s)" % (
                        etapa, passo, tot, segs // 60, segs % 60)
                    if eta is not None and eta > 0:
                        txt += " · ~%d min %02d s restantes" % (eta // 60, eta % 60)
                else:
                    txt = "%s... %d min %02d s" % (etapa, segs // 60, segs % 60)
                agora = time.time()
                gravar = (agora - ultimo_save[0]) >= 15.0
                if gravar:
                    ultimo_save[0] = agora
                self._marcar(
                    hid, numero, salvar=gravar,
                    fase="gerando", progresso=pct,
                    passo=passo, total_passos=tot, eta_s=eta,
                    etapa_nome=etapa, fase_texto=txt,
                )

            # F2: enquanto a geracao roda, o motor nao pode ser
            # declarado caido pelo vigia de saude.
            self.motor.geracao_ativa = True
            try:
                item = cliente.acompanhar(
                    prompt_id,
                    cfg["geracao_timeout_s"],
                    ao_progresso=prog,
                    ao_preview=self._definir_preview,
                    deve_cancelar=lambda: self.cancelar_pedido,
                    inatividade_s=cfg.get("geracao_inatividade_s", 600),
                )
            finally:
                self.motor.geracao_ativa = False
            if item is None or self.cancelar_pedido:
                self._marcar(hid, numero, status="nova", fase=None,
                             progresso=None, passo=None, eta_s=None,
                             fase_texto=None, etapa_nome=None)
                return
            nome_arq, sub, tipo = cliente.arquivo_gerado(item)
            pasta_bruto = os.path.join(cfg["brutos_dir"], hid)
            os.makedirs(pasta_bruto, exist_ok=True)
            bruto = os.path.join(pasta_bruto, "cena-%s-bruto.mp4" % numero)
            self._marcar(hid, numero, salvar=False,
                         etapa_nome="Baixando video bruto",
                         fase_texto="Recebendo quadros do motor...")
            cliente.baixar(nome_arq, sub, tipo, bruto)
        except ErroComfy as e:
            trecho = e.tecnico or self.motor.ler_log(30)
            self._marcar(hid, numero, status="erro", fase=None,
                         erro=e.simples, tecnico=trecho)
            return

        if motor_wan:
            # O bruto do Wan nasce em 480x832 a 16 fps; a conferencia
            # do pos.py e fixa do LTX (576x1024). Mesma faixa de
            # duracao/tamanho da receita, nas dimensoes do Wan.
            _dur = frames / float(receita.get("fps_bruto") or 16)
            problemas = pos.conferir(
                bruto,
                int(receita.get("largura", 480)),
                int(receita.get("altura", 832)),
                round(_dur * 0.72, 1), round(_dur * 1.32, 1),
                45 * 1024)
        else:
            problemas = pos.conferir_bruto(
                bruto, frames=frames,
                fps=float(receita.get("fps_saida") or 25))
        if problemas:
            self._marcar(hid, numero, status="erro", fase=None,
                         erro="O motor gerou um video fora do esperado ("
                              + "; ".join(problemas)
                              + "). Tente de novo.")
            return

        # F12: cancelar vale tambem no acabamento — sem esta
        # checagem, o "parar" era ignorado e a cena virava pronta.
        if self.cancelar_pedido:
            self._marcar(hid, numero, status="nova", fase=None,
                         progresso=None, passo=None, eta_s=None,
                         fase_texto=None, etapa_nome=None)
            return

        self._marcar(hid, numero, status="acabamento", fase="acabamento",
                     progresso=96, etapa_nome="Acabamento final (%s)" % estilo["badge"],
                     fase_texto="Aplicando acabamento %s..." % estilo["badge"])
        # Portao de qualidade: o acabamento NAO vai mais direto para
        # a pasta de videos. Ele vira uma TENTATIVA guardada em
        # brutos/tentativas e a cena fica em revisao ate o Fernando
        # aprovar; so a aprovacao publica na saida.
        k = len(self.estado_cena(hid, numero).get("tentativas") or []) + 1
        pasta_tent = os.path.join(cfg["brutos_dir"], "tentativas", hid)
        os.makedirs(pasta_tent, exist_ok=True)
        video_tent = os.path.join(pasta_tent,
                                  "cena-%s-t%d.mp4" % (numero, k))
        try:
            pos.processar(
                bruto, video_tent, estilo=estilo,
                modo_leve=bool(cfg.get("modo_leve")),
            )
        except pos.ErroPos as e:
            self._marcar(hid, numero, status="erro", fase=None, erro=str(e))
            return

        # F12 (segunda checagem): o cancelar pode ter chegado
        # durante o ffmpeg do acabamento.
        if self.cancelar_pedido:
            try:
                if os.path.exists(video_tent):
                    os.remove(video_tent)
            except OSError:
                pass
            self._marcar(hid, numero, status="nova", fase=None,
                         progresso=None, passo=None, eta_s=None,
                         fase_texto=None, etapa_nome=None)
            return

        self._marcar(hid, numero, fase="conferindo", progresso=99,
                     etapa_nome="Conferencia de qualidade",
                     fase_texto="Conferindo dimensao, duracao e arquivo...")
        problemas = pos.conferir_final(
            video_tent, frames=frames,
            fps=float(receita.get("fps_saida") or 25))
        if problemas:
            try:
                if os.path.exists(video_tent):
                    os.remove(video_tent)
            except OSError:
                pass
            self._marcar(hid, numero, status="erro", fase=None,
                         erro="O video final nao passou na conferencia ("
                              + "; ".join(problemas) + ").")
            return
        self._registrar_tentativa(hid, numero, seed_usada, video_tent, k)
        self._marcar(hid, numero, status="revisao", fase=None, progresso=100,
                     passo=receita["steps"], total_passos=receita["steps"],
                     eta_s=0, etapa_nome="Aguardando revisao",
                     fase_texto="Video pronto. Aprove, peca nova "
                                "tentativa ou rejeite.",
                     erro=None, tecnico=None,
                     estilo=estilo["id"], receita=receita["id"])

    # ---------- visao para a tela ----------
    def _historias_visao(self):
        # F25: o polling pede a visao a cada 1,2 s; revarrer a
        # biblioteca do disco em toda chamada e desperdicio e
        # superficie de excecao. Cache curto (3 s) so da varredura;
        # o estado das cenas continua lido ao vivo a cada chamada.
        agora = time.time()
        if self._descobrir_cache is not None \
                and agora - self._descobrir_ts < 3.0:
            return self._descobrir_cache
        historias = biblioteca.descobrir(
            self.cfg["biblioteca_dir"], incluir_arquivadas=True
        )
        self._descobrir_cache = historias
        self._descobrir_ts = agora
        return historias

    def visao(self):
        historias = self._historias_visao()
        saida = []
        pendentes_total = 0
        aguardando_revisao = 0
        for h in historias:
            cenas = []
            prontas = 0
            for c in h["cenas"]:
                st = self.estado_cena(h["id"], c["numero"])
                status = st.get("status", "nova")
                if status == "pronta":
                    prontas += 1
                elif status == "revisao":
                    aguardando_revisao += 1
                elif not h.get("arquivada", False):
                    pendentes_total += 1
                tentativas = []
                for tent in st.get("tentativas") or []:
                    if not isinstance(tent, dict):
                        continue
                    tentativas.append({
                        "seed": tent.get("seed"),
                        "quando": tent.get("quando"),
                        "veredito": tent.get("veredito", "aguardando"),
                        "quadros": [
                            "/quadro/%s/%s" % (h["id"], os.path.basename(q))
                            for q in (tent.get("quadros") or [])
                        ],
                    })
                cenas.append({
                    "numero": c["numero"],
                    "arquivo": c["arquivo"],
                    "titulo": c["titulo"],
                    "movimento": c["movimento"],
                    "prompt": c["prompt"],
                    "ultimo_ajuste": c.get("ultimo_ajuste", ""),
                    "status": status,
                    "fase": st.get("fase"),
                    "fase_texto": st.get("fase_texto"),
                    "etapa_nome": st.get("etapa_nome"),
                    "progresso": st.get("progresso"),
                    "passo": st.get("passo"),
                    "total_passos": st.get("total_passos"),
                    "eta_s": st.get("eta_s"),
                    "erro": st.get("erro"),
                    "tecnico": st.get("tecnico"),
                    "saida": st.get("saida"),
                    "tentativas": tentativas,
                })
            saida.append({
                "id": h["id"],
                "titulo": h["titulo"],
                "referencia": h["referencia"],
                "estilo": h.get("estilo", "papercraft-stopmotion"),
                "receita": h.get("receita", "rapida"),
                "arquivada": bool(h.get("arquivada", False)),
                "cenas": cenas,
                "prontas": prontas,
                "total": len(cenas),
            })
        with self.lock:
            fila_n = len(self.fila)
            atual = dict(self.atual) if self.atual else None
            pausada = self.pausada
            prev_seq = self._preview_seq
            tem_prev = self._preview_bytes is not None
            erro_estado = self.erro_estado
        return {
            "motor": self.motor.status(),
            "erro_estado": erro_estado,
            "historias": saida,
            "estilos": [
                {"id": e["id"], "nome": e["nome"], "badge": e["badge"],
                 "descricao": e["descricao"], "sagrado": e.get("sagrado", False)}
                for e in estilos_mod.listar(self.cfg.get("estilos_dir"))
            ],
            "receitas": estilos_mod.listar_receitas(),
            "modo_leve": bool(self.cfg.get("modo_leve")),
            "receita_padrao": self.cfg.get("receita_padrao", "rapida"),
            "pausada": pausada,
            "fila": fila_n,
            "pendentes_total": pendentes_total,
            "aguardando_revisao": aguardando_revisao,
            "atual": atual,
            "preview_seq": prev_seq if tem_prev else 0,
            "saida_dir": self.cfg["saida_dir"],
            "biblioteca_dir": self.cfg["biblioteca_dir"],
        }
