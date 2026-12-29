# -*- coding: utf-8 -*-
"""Estado do projeto: sqlite, retomada e trava. Sem motor."""
import ast
import os
import subprocess
import sys
import tempfile
import time
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from app import estado, projetos
from app.instancia import adquirir, caminho_padrao, soltar
from app.roteiro import conferir
from tests.test_roteiro import exemplo_banco, tocar

DUAS = """# Duas figuras

- prompt_estilo: cut paper stop motion
- duracao_alvo_s: 2
- acabamento: nenhum

## Personagens

- Ana: pessoa de papel
  - corpo: humanoide
  - mestre: personagens/ana.png
- Beto: pessoa de papel
  - corpo: humanoide
  - mestre: personagens/beto.png

## Cena 1 - As duas se movem

- momento: as duas se movem
- base: bases/cena-01.png
- prato: bases/cena-01-prato.png
- acao: cada uma faz um gesto

### Sequencia 1.1 - Ana acena

- personagem: Ana
- ciclo: nenhum
- repeticoes: 1

| pose | deslocamento | quadros |
| --- | --- | --- |
| 1 | cabeca.giro +1 | 12 |
| 2 | palpebra.fecha | 12 |

### Sequencia 1.2 - Beto acena

- personagem: Beto
- ciclo: nenhum
- repeticoes: 1

| pose | deslocamento | quadros |
| --- | --- | --- |
| 1 | cabeca.giro +1 | 12 |
| 2 | palpebra.abre | 12 |

- duracao_s: 2
- total_poses: 4
- risco_mao: baixo

## Resumo

| cena | titulo | poses | segundos | risco_mao |
| --- | --- | --- | --- | --- |
| 1 | As duas se movem | 4 | 2 | baixo |

- duracao_total_s: 2
- total_poses: 4
"""


def _plano(texto):
    rel = conferir(texto)
    if not rel["ok"]:
        raise AssertionError(rel["erros"])
    return rel["plano"]


def _pose(visao, pid):
    for cena in visao["cenas"]:
        for seq in cena["sequencias"]:
            for pose in seq["poses"]:
                if pose["id"] == pid:
                    return pose
    return None


def _seq(visao, numero):
    for cena in visao["cenas"]:
        for seq in cena["sequencias"]:
            if seq["numero"] == numero:
                return seq
    return None


def _segurar():
    caminho, sinal = sys.argv[2], sys.argv[3]
    if not adquirir(caminho):
        sys.exit(2)
    with open(sinal, "w", encoding="utf-8") as f:
        f.write("segura\n")
    limite = time.time() + 15
    while time.time() < limite and not os.path.exists(sinal + ".solta"):
        time.sleep(0.05)
    soltar()
    sys.exit(0)


class TestEstado(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pasta = self.tmp.name

    def tearDown(self):
        soltar()
        self.tmp.cleanup()

    def test_pragmas_e_escritor(self):
        est = estado.abrir(self.pasta)
        try:
            pragmas = est.pragmas()
            self.assertEqual(pragmas["journal_mode"].lower(), "wal")
            self.assertEqual(pragmas["synchronous"], 2)
            self.assertEqual(pragmas["busy_timeout"], 5000)
            self.assertTrue(est._thread.is_alive())
            self.assertEqual(est._thread.name, "papelvivo-estado")
        finally:
            est.fechar()
        self.assertFalse(est._thread.is_alive())

    def test_banco_e_retomada(self):
        estado.materializar_pasta(self.pasta, _plano(exemplo_banco()))
        est = estado.abrir(self.pasta)
        try:
            visao = est.visao()
            geradoras = [
                p for c in visao["cenas"] for s in c["sequencias"] for p in s["poses"] if p["gera"]
            ]
            self.assertEqual(len(geradoras), 9)
            self.assertEqual(_pose(visao, "c01-s01-p000")["estado"], "gerada")
            self.assertFalse(_pose(visao, "c01-s01-p000")["gera"])
            self.assertTrue(all(p["estado"] == "nova" for p in geradoras))
            self.assertEqual(len(_seq(visao, "2.1")["poses"]), 4)
            est.marcar_pose("c01-s01-p001", "gerada")
            est.marcar_pose("c01-s01-p002", "na_fila")
            est.marcar_pose("c01-s01-p003", "gerando")
            est.marcar_pose("c01-s01-p005", "erro", erro="parou")
            for n in range(1, 5):
                est.marcar_pose("c02-s01-p00%d" % n, "gerada")
            self.assertEqual(_seq(est.visao(), "2.1")["estado"], "revisao")
        finally:
            est.fechar()

        est = estado.abrir(self.pasta)
        try:
            visao = est.visao()
            fora = est.ler()
            self.assertEqual(_pose(visao, "c01-s01-p001")["estado"], "gerada")
            self.assertEqual(_pose(visao, "c01-s01-p002")["estado"], "na_fila")
            self.assertEqual(_pose(visao, "c01-s01-p003")["estado"], "na_fila")
            self.assertEqual(_pose(visao, "c01-s01-p005")["estado"], "erro")
            self.assertEqual(_pose(visao, "c01-s01-p000")["estado"], "gerada")
            self.assertEqual(_seq(visao, "2.1")["estado"], "revisao")
            self.assertEqual(_pose(fora, "c01-s01-p003")["estado"], "na_fila")
            self.assertEqual(_seq(fora, "2.1")["estado"], "revisao")
            self.assertTrue(est.aprovar_sequencia("2.1"))
            self.assertEqual(_seq(est.visao(), "2.1")["estado"], "pronta")
        finally:
            est.fechar()

        est = estado.abrir(self.pasta)
        try:
            visao = est.visao()
            self.assertEqual(_seq(visao, "2.1")["estado"], "pronta")
            self.assertEqual(_pose(visao, "c02-s01-p001")["estado"], "gerada")
            self.assertEqual(_pose(visao, "c01-s01-p003")["estado"], "na_fila")
            self.assertEqual(_pose(visao, "c01-s01-p005")["estado"], "erro")
            self.assertFalse(est.aprovar_cena(1))
            self.assertTrue(est.aprovar_cena(2))
            self.assertEqual(_seq(est.visao(), "2.1")["estado"], "pronta")
        finally:
            est.fechar()

    def test_os_dois_personagens_entram_e_a_refacao_e_so_da_pose(self):
        estado.materializar_pasta(self.pasta, _plano(DUAS))
        est = estado.abrir(self.pasta)
        try:
            visao = est.visao()
            pessoas = [s["personagem"] for c in visao["cenas"] for s in c["sequencias"]]
            self.assertEqual(pessoas, ["Ana", "Beto"])
            self.assertEqual(est.enfileirar_cena(1)["enfileirada"], "c01-s01-p001")
            time.sleep(0.2)
            visao = est.visao()
            self.assertEqual(_pose(visao, "c01-s01-p001")["estado"], "na_fila")
            self.assertEqual(_pose(visao, "c01-s01-p002")["estado"], "nova")
            self.assertEqual(_pose(visao, "c01-s02-p001")["estado"], "nova")
            est.marcar_pose("c01-s01-p001", "gerada")
            est.marcar_pose("c01-s01-p002", "gerada")
            self.assertEqual(_seq(est.visao(), "1.1")["estado"], "revisao")
            self.assertIsNone(est.enfileirar_cena(1)["enfileirada"])
            self.assertTrue(est.aprovar_sequencia("1.1"))
            self.assertEqual(est.enfileirar_cena(1)["enfileirada"], "c01-s02-p001")
            self.assertEqual(_pose(est.visao(), "c01-s02-p002")["estado"], "nova")

            for pid in ("c01-s01-p001", "c01-s01-p002", "c01-s02-p001", "c01-s02-p002"):
                est.marcar_pose(pid, "gerada")
            origem = os.path.join(self.pasta, "poses", "c01-s01-p001.png")
            os.makedirs(os.path.dirname(origem), exist_ok=True)
            with open(origem, "wb") as f:
                f.write(b"png")
            est.refazer("c01-s01-p001", ajuste="o gesto ficou largo")
            visao = est.visao()
            refeita = _pose(visao, "c01-s01-p001")
            self.assertEqual(refeita["estado"], "na_fila")
            self.assertTrue(refeita["vai_ser_refeita"])
            self.assertEqual(refeita["ajuste"], "o gesto ficou largo")
            self.assertIsNotNone(refeita["seed"])
            for pid in ("c01-s01-p002", "c01-s02-p001", "c01-s02-p002"):
                self.assertEqual(_pose(visao, pid)["estado"], "gerada")
                self.assertFalse(_pose(visao, pid)["vai_ser_refeita"])
            self.assertTrue(os.path.isfile(origem))
            copias = os.listdir(os.path.join(self.pasta, "tentativas"))
            self.assertEqual(len(copias), 1)
            self.assertTrue(copias[0].startswith("c01-s01-p001-seed"))
            self.assertNotIn(
                "invalida",
                [p["estado"] for c in visao["cenas"] for s in c["sequencias"] for p in s["poses"]],
            )
        finally:
            est.fechar()

    def test_guardar_cria_estado_e_regravar_o_roteiro_apaga(self):
        meta = projetos.criar(self.pasta, "Banco")
        pasta = os.path.join(self.pasta, meta["id"])
        tocar(
            pasta,
            "personagens/nara.png",
            "bases/cena-01.png",
            "bases/cena-01-prato.png",
            "bases/cena-02.png",
            "bases/cena-02-prato.png",
        )
        self.assertTrue(projetos.conferir_projeto(self.pasta, meta["id"], exemplo_banco())["ok"])
        guardado = projetos.guardar_plano(self.pasta, meta["id"], False)
        self.assertTrue(guardado["escrito"])
        self.assertTrue(os.path.isfile(os.path.join(pasta, "estado.sqlite")))
        est = estado.abrir(pasta)
        try:
            geradoras = [
                p
                for c in est.visao()["cenas"]
                for s in c["sequencias"]
                for p in s["poses"]
                if p["gera"]
            ]
            self.assertEqual(len(geradoras), 9)
        finally:
            est.fechar()
        projetos.gravar_roteiro(self.pasta, meta["id"], exemplo_banco())
        self.assertFalse(os.path.exists(os.path.join(pasta, "plano.json")))
        self.assertFalse(os.path.exists(os.path.join(pasta, "estado.sqlite")))
        self.assertFalse(os.path.exists(os.path.join(pasta, "estado.sqlite-wal")))

    def test_modulos_nao_chamam_o_motor(self):
        for nome in ("estado.py", "instancia.py"):
            caminho = os.path.join(RAIZ, "app", nome)
            with open(caminho, encoding="utf-8") as f:
                arvore = ast.parse(f.read())
            citados = set()
            for nodo in ast.walk(arvore):
                if isinstance(nodo, ast.Import):
                    for alias in nodo.names:
                        citados.add(alias.name)
                elif isinstance(nodo, ast.ImportFrom):
                    if nodo.module:
                        citados.add(nodo.module)
                    for alias in nodo.names:
                        citados.add(alias.name)
            for proibido in ("motor", "comfy", "workflow", "workflow_wan", "fila"):
                self.assertNotIn(proibido, citados, nome)

    def test_trava_de_instancia(self):
        dados = os.path.join(self.pasta, "dados")
        caminho = caminho_padrao(dados)
        sinal = os.path.join(self.pasta, "sinal")
        proc = subprocess.Popen(
            [sys.executable, os.path.join(os.path.dirname(__file__), "test_estado.py"),
             "--segurar", caminho, sinal],
            cwd=RAIZ,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            limite = time.time() + 8
            while time.time() < limite and not os.path.exists(sinal):
                if proc.poll() is not None:
                    saida = proc.stderr.read().decode("utf-8", "replace")
                    self.fail("filho saiu antes da trava: %s" % saida)
                time.sleep(0.05)
            self.assertTrue(os.path.exists(sinal))
            self.assertFalse(adquirir(caminho))
            with open(sinal + ".solta", "w", encoding="utf-8") as f:
                f.write("solta\n")
            proc.wait(timeout=8)
            self.assertEqual(proc.returncode, 0)
            self.assertTrue(adquirir(caminho))
            soltar()
            with open(caminho, "r", encoding="utf-8") as f:
                conteudo = f.read()
            self.assertNotIn(str(os.getpid()), conteudo)
            self.assertNotIn("pid", conteudo.lower())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            for canal in (proc.stdout, proc.stderr):
                if canal is not None:
                    canal.close()
            soltar()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--segurar":
        _segurar()
    else:
        unittest.main()
