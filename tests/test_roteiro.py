# -*- coding: utf-8 -*-
"""Contrato do roteiro e gravacao do plano. Sem motor."""
import json
import os
import re
import tempfile
import unittest

from app.biblioteca import _slugificar
from app import projetos
from app.roteiro import conferir, frase_humana

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PROIBIDO = re.compile(r"teto|limite|m[aá]ximo", re.IGNORECASE)


def _seg(quadros):
    return ("%.6f" % (quadros / 24.0)).rstrip("0").rstrip(".")


def _sem_teto(caso, rel):
    for grupo in (rel.get("erros") or [], rel.get("avisos") or []):
        for item in grupo:
            if _PROIBIDO.search(item.get("mensagem") or ""):
                raise AssertionError("%s: %s" % (caso, item))


def exemplo_banco():
    caminho = os.path.join(RAIZ, "docs", "arquitetura-stop-motion.md")
    with open(caminho, encoding="utf-8") as f:
        texto = f.read()
    i = texto.find("### Exemplo curto")
    if i < 0:
        raise AssertionError("exemplo curto sumiu do documento")
    trecho = texto[i:]
    ini = trecho.find("```markdown\n")
    if ini < 0:
        raise AssertionError("cerca do exemplo sumiu")
    ini = trecho.find("\n", ini) + 1
    fim = trecho.find("\n```", ini)
    return trecho[ini:fim] + "\n"


def montar(poses, corpo="humanoide", ciclo="nenhum", reps=1, risco="baixo",
           cadencia="twos", cadencia_seq=None, fps=None, extra="",
           mestre="personagens/nara.png", base="bases/cena-01.png",
           prato="bases/cena-01-prato.png", coluna=True,
           titulo="Historia Curta", cena="Um gesto",
           duracao_alvo=None, total_cena=None):
    passo = 3 if (cadencia_seq or cadencia) == "threes" else 2
    resolvidos = []
    for indice, desloc, q in poses:
        if q is None:
            resolvidos.append((indice, desloc, passo, ""))
        else:
            resolvidos.append((indice, desloc, q, str(q)))
    pose0 = sum(q for i, _d, q, _c in resolvidos if i == 0)
    resto = sum(q for i, _d, q, _c in resolvidos if i != 0)
    geradas = sum(1 for i, d, _q, _c in resolvidos if i != 0 and d != "igual")
    quadros = pose0 + resto * reps
    certo = _seg(quadros)
    alvo = certo if duracao_alvo is None else duracao_alvo
    total = geradas if total_cena is None else total_cena
    linhas = [
        "# %s" % titulo,
        "",
        "- estilo_visual: papel recortado",
        "- prompt_estilo: cut paper stop motion",
        "- duracao_alvo_s: %s" % alvo,
    ]
    if fps is not None:
        linhas.append("- fps: %s" % fps)
    linhas += [
        "- cadencia_padrao: %s" % cadencia,
        "- acabamento: nenhum",
    ]
    if extra:
        linhas.append(extra.rstrip("\n"))
    linhas += [
        "",
        "## Personagens",
        "",
        "- Nara: pessoa de papel",
        "  - corpo: %s" % corpo,
        "  - mestre: %s" % mestre,
        "",
        "## Cena 1 - %s" % cena,
        "",
        "- momento: um gesto",
        "- base: %s" % base,
        "- prato: %s" % prato,
        "- acao: um gesto pequeno",
        "",
        "### Sequencia 1.1 - Gesto",
        "",
        "- personagem: Nara",
    ]
    if cadencia_seq:
        linhas.append("- cadencia: %s" % cadencia_seq)
    linhas += [
        "- ciclo: %s" % ciclo,
        "- repeticoes: %s" % reps,
        "",
    ]
    if coluna:
        linhas.append("| pose | deslocamento | quadros |")
        linhas.append("| --- | --- | --- |")
        for indice, desloc, _q, celula in resolvidos:
            linhas.append("| %s | %s | %s |" % (indice, desloc, celula))
    else:
        linhas.append("| pose | deslocamento |")
        linhas.append("| --- | --- |")
        for indice, desloc, _q, _celula in resolvidos:
            linhas.append("| %s | %s |" % (indice, desloc))
    linhas += [
        "",
        "- duracao_s: %s" % certo,
        "- total_poses: %s" % total,
        "- risco_mao: %s" % risco,
        "",
        "## Resumo",
        "",
        "| cena | titulo | poses | segundos | risco_mao |",
        "| --- | --- | --- | --- | --- |",
        "| 1 | %s | %s | %s | %s |" % (cena, total, certo, risco),
        "",
        "- duracao_total_s: %s" % certo,
        "- total_poses: %s" % total,
        "",
    ]
    return "\n".join(linhas)


def tocar(pasta, *relativos):
    for rel in relativos:
        caminho = os.path.join(pasta, *rel.split("/"))
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        with open(caminho, "wb") as f:
            f.write(b"x")


def _poses(rel):
    return rel["plano"]["cenas"][0]["sequencias"][0]["poses"]


class TestRoteiro(unittest.TestCase):
    def test_banco_da_praca(self):
        texto = exemplo_banco()
        rel = conferir(texto)
        self.assertTrue(rel["ok"], rel["erros"])
        _sem_teto("banco", rel)
        totais = rel["plano"]["totais"]
        self.assertEqual(totais["cenas"], 2)
        self.assertEqual(totais["poses"], 9)
        self.assertEqual(totais["quadros"], 48)
        self.assertEqual(totais["duracao_s"], 2.0)
        cenas = rel["plano"]["cenas"]
        self.assertEqual([c["risco_mao"] for c in cenas], ["baixo", "medio"])
        self.assertEqual(cenas[0]["total_poses"], 5)
        self.assertEqual(cenas[1]["total_poses"], 4)
        self.assertEqual(cenas[1]["exibicoes"], 12)
        self.assertEqual(cenas[1]["sequencias"][0]["repeticoes"], 3)
        pose0 = cenas[0]["sequencias"][0]["poses"][0]
        self.assertEqual(pose0["indice"], 0)
        self.assertFalse(pose0["gera"])
        self.assertEqual(pose0["frase"], "repete a pose anterior")
        self.assertEqual(cenas[0]["sequencias"][0]["poses"][1]["frase"], "cabeca giro +10 graus")
        self.assertEqual(len(rel["avisos"]), 1)
        self.assertIn("acento de 6", rel["avisos"][0]["mensagem"])

    def test_banco_com_arquivos(self):
        with tempfile.TemporaryDirectory() as pasta:
            tocar(
                pasta,
                "personagens/nara.png",
                "bases/cena-01.png",
                "bases/cena-01-prato.png",
                "bases/cena-02.png",
                "bases/cena-02-prato.png",
            )
            rel = conferir(exemplo_banco(), pasta=pasta)
            self.assertTrue(rel["ok"], rel["erros"])
            self.assertEqual(rel["plano"]["totais"]["poses"], 9)

    def test_arquivo_ausente_aponta_a_linha(self):
        texto = montar([(1, "cabeca.giro +1", 24)])
        with tempfile.TemporaryDirectory() as pasta:
            rel = conferir(texto, pasta=pasta)
        self.assertFalse(rel["ok"])
        achados = [e for e in rel["erros"] if "arquivo ausente: personagens/nara.png" in e["mensagem"]]
        self.assertTrue(achados, rel["erros"])
        linha = texto.splitlines().index("  - mestre: personagens/nara.png") + 1
        self.assertEqual(achados[0]["linha"], linha)
        self.assertEqual(achados[0]["arquivo"], "roteiro.md")

    def test_caminho_fora_e_absoluto(self):
        rel = conferir(montar([(1, "cabeca.giro +1", 24)], mestre="../segredo.png"))
        self.assertTrue(any("sai da pasta" in e["mensagem"] for e in rel["erros"]), rel["erros"])
        rel = conferir(montar([(1, "cabeca.giro +1", 24)], base="E:/fora.png"))
        self.assertTrue(any("absoluto" in e["mensagem"] for e in rel["erros"]), rel["erros"])
        rel = conferir(montar([(1, "cabeca.giro +1", 24)], extra="- narracao: C:/voz.wav"))
        self.assertTrue(any("absoluto" in e["mensagem"] for e in rel["erros"]), rel["erros"])

    def test_textura_so_existe_quando_a_pasta_existe(self):
        texto = montar([(1, "cabeca.giro +1", 24)], extra="- textura: texturas/folha.png")
        self.assertTrue(conferir(texto)["ok"], conferir(texto)["erros"])
        with tempfile.TemporaryDirectory() as pasta:
            rel = conferir(texto, pasta=pasta)
        self.assertTrue(any("arquivo ausente: texturas/folha.png" in e["mensagem"] for e in rel["erros"]))

    def test_rotulo_desconhecido_fps_e_personagem(self):
        rel = conferir(montar([(1, "cabeca.giro +1", 24)], extra="- cor: azul"))
        self.assertTrue(any(e["mensagem"] == "rotulo desconhecido: cor" for e in rel["erros"]), rel["erros"])
        rel = conferir(montar([(1, "cabeca.giro +1", 24)], fps=25))
        self.assertTrue(any(e["mensagem"] == "fps so pode ser 24" for e in rel["erros"]), rel["erros"])
        texto = montar([(1, "cabeca.giro +1", 24)]).replace("- personagem: Nara", "- personagem: Outra")
        rel = conferir(texto)
        self.assertTrue(any("personagem desconhecido: Outra" in e["mensagem"] for e in rel["erros"]))
        texto = montar([(1, "cabeca.giro +1", 24)]).replace("## Resumo", "## Notas\n\n## Resumo")
        rel = conferir(texto)
        self.assertTrue(any("secao inesperada" in e["mensagem"] for e in rel["erros"]))
        texto = montar([(1, "cabeca.giro +1", 24)]).replace("## Cena 1 -", "## Cena 2 -")
        rel = conferir(texto)
        self.assertTrue(any("fora de ordem" in e["mensagem"] for e in rel["erros"]))

    def test_contas_divergentes(self):
        rel = conferir(montar([(1, "cabeca.giro +1", 24)], duracao_alvo="9"))
        self.assertTrue(any(
            "duracao_alvo_s escrito 9" in e["mensagem"] and "contado" in e["mensagem"]
            for e in rel["erros"]
        ), rel["erros"])
        rel = conferir(montar([(1, "cabeca.giro +1", 24)], total_cena=99))
        self.assertTrue(any(
            "total_poses escrito 99, contado 1" in e["mensagem"] for e in rel["erros"]
        ), rel["erros"])

    def test_quadros_explicitos_e_omissos(self):
        for n in (1, 100, 2000):
            rel = conferir(montar([(1, "cabeca.giro +1", n)]))
            self.assertTrue(rel["ok"], (n, rel["erros"]))
            self.assertEqual(_poses(rel)[0]["quadros"], n)
            self.assertEqual(rel["avisos"], [])
            _sem_teto("quadros %s" % n, rel)
        rel = conferir(montar([(1, "cabeca.giro +1", None)]))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(_poses(rel)[0]["quadros"], 2)
        rel = conferir(montar([(1, "cabeca.giro +1", None)], coluna=False))
        self.assertEqual(_poses(rel)[0]["quadros"], 2)
        rel = conferir(montar([(1, "cabeca.giro +1", None)], cadencia="threes"))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(_poses(rel)[0]["quadros"], 3)
        base = montar([(1, "cabeca.giro +1", 2)])
        for celula, trecho in (
            ("0", "menor que 1"),
            ("-3", "menor que 1"),
            ("2.5", "nao e inteiro"),
            ("x", "nao e inteiro"),
        ):
            texto = base.replace(
                "| 1 | cabeca.giro +1 | 2 |",
                "| 1 | cabeca.giro +1 | %s |" % celula,
            )
            rel = conferir(texto)
            self.assertTrue(any(trecho in e["mensagem"] for e in rel["erros"]), (celula, rel["erros"]))

    def test_duas_mil_poses(self):
        poses = [(i, "cabeca.giro +1", None) for i in range(1, 2001)]
        rel = conferir(montar(poses))
        self.assertTrue(rel["ok"], rel["erros"][:5])
        _sem_teto("2000", rel)
        lista = _poses(rel)
        self.assertEqual(len(lista), 2000)
        self.assertEqual(lista[0]["indice"], 1)
        self.assertEqual(lista[-1]["indice"], 2000)
        self.assertTrue(all(p["quadros"] == 2 and p["gera"] for p in lista))
        self.assertEqual(rel["plano"]["totais"]["poses"], 2000)
        self.assertEqual(rel["plano"]["totais"]["quadros"], 4000)
        self.assertAlmostEqual(rel["plano"]["totais"]["duracao_s"], 4000 / 24.0)

    def test_vocabulario_e_risco(self):
        rel = conferir(montar([(1, "cabeca.giro +20", 2)]))
        self.assertTrue(any("gesto amplo demais" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "cabeca.giro \u221210", 2)]))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertIn("-10", _poses(rel)[0]["frase"])
        rel = conferir(montar([(1, "cabeca.giro +10", 2)], corpo="outro", risco="alto"))
        self.assertTrue(any("inventaria uma pose" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "palpebra.fecha", 2)], corpo="outro", risco="alto"))
        self.assertTrue(any("inventaria uma pose" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "desloca +10 +0", 2)], corpo="humanoide"))
        self.assertTrue(any("inventaria uma pose" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "desloca +10 +0", 24)], corpo="outro", risco="alto"))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(rel["plano"]["cenas"][0]["risco_mao"], "alto")
        self.assertEqual(_poses(rel)[0]["frase"], "desloca +10 +0 px")
        rel = conferir(montar([(1, "desloca +24 -24", 2)], corpo="outro", risco="alto"))
        self.assertTrue(rel["ok"], rel["erros"])
        rel = conferir(montar([(1, "desloca +25 +0", 2)], corpo="outro", risco="alto"))
        self.assertTrue(any("grande demais" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "gira +10", 2)], corpo="outro", risco="alto"))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(_poses(rel)[0]["frase"], "gira o recorte +10 graus")
        rel = conferir(montar([(1, "gira +11", 2)], corpo="outro", risco="alto"))
        self.assertTrue(any("giro grande demais" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "gira +1", 2)]))
        self.assertTrue(any("inventaria uma pose" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "respiracao +8", 2)]))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(_poses(rel)[0]["frase"], "respiracao +8")
        rel = conferir(montar([(1, "respiracao +9", 2)]))
        self.assertTrue(any("respiracao pede" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "ciclo.caminhada 1", 2)], ciclo="caminhada", risco="medio"))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(_poses(rel)[0]["frase"], "passo 1 do ciclo de caminhada")
        self.assertEqual(rel["plano"]["cenas"][0]["risco_mao"], "medio")
        rel = conferir(montar([(1, "ciclo.caminhada 9", 2)], ciclo="caminhada", risco="medio"))
        self.assertTrue(any("nao existe no ciclo" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(montar([(1, "ciclo.caminhada 1", 2)], risco="medio"))
        self.assertTrue(any("pede ciclo: caminhada" in e["mensagem"] for e in rel["erros"]))

    def test_acento_e_respiro(self):
        rel = conferir(montar([(1, "igual", 8)]))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(rel["avisos"], [])
        self.assertEqual(rel["plano"]["totais"]["poses"], 0)
        rel = conferir(montar([(1, "igual", 4)]))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertTrue(rel["avisos"])
        self.assertIn("acento", rel["avisos"][0]["mensagem"])
        rel = conferir(montar([(1, "igual", 4), (2, "palpebra.fecha", 2)]))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(rel["avisos"], [])

    def test_ombro_passa_de_90(self):
        seis = [(i, "braco_esq.ombro +15", 2) for i in range(1, 7)]
        rel = conferir(montar(seis, risco="medio"))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(rel["plano"]["cenas"][0]["risco_mao"], "medio")
        sete = [(i, "braco_esq.ombro +15", 2) for i in range(1, 8)]
        rel = conferir(montar(sete, risco="alto"))
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertEqual(rel["plano"]["cenas"][0]["risco_mao"], "alto")

    def test_repeticoes_sem_ciclo(self):
        rel = conferir(montar([
            (0, "igual", 2),
            (1, "cabeca.giro +1", 2),
        ], reps=3))
        self.assertTrue(rel["ok"], rel["erros"])
        seq = rel["plano"]["cenas"][0]["sequencias"][0]
        self.assertEqual(seq["total_poses"], 1)
        self.assertEqual(seq["exibicoes"], 4)
        self.assertEqual(seq["quadros"], 8)
        self.assertEqual(rel["plano"]["totais"]["poses"], 1)

    def test_frase_e_lacuna_de_pose(self):
        self.assertEqual(frase_humana("igual"), "repete a pose anterior")
        texto = montar([
            (1, "cabeca.giro +1", 2),
            (2, "cabeca.giro +1", 2),
        ]).replace("| 2 | cabeca.giro +1 | 2 |", "| 3 | cabeca.giro +1 | 2 |")
        rel = conferir(texto)
        self.assertTrue(any("pose 3 fora de ordem" in e["mensagem"] for e in rel["erros"]))
        rel = conferir(" \n\n ")
        self.assertFalse(rel["ok"])
        self.assertIsNone(rel["plano"])

    def test_personagem_repetido(self):
        bloco = (
            "- Nara: pessoa de papel\n"
            "  - corpo: humanoide\n"
            "  - mestre: personagens/nara.png\n"
        )
        texto = montar([(1, "cabeca.giro +1", 24)]).replace(bloco, bloco + bloco)
        rel = conferir(texto)
        self.assertTrue(any("personagem repetido" in e["mensagem"] for e in rel["erros"]))


class TestProjetos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raiz = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_criar(self):
        self.assertEqual(projetos._slugificar("O Banco da Praça"), "o-banco-da-praca")
        self.assertEqual(projetos._slugificar("O Banco da Praça"), _slugificar("O Banco da Praça"))
        self.assertEqual(projetos._slugificar("!!!"), "historia")
        meta = projetos.criar(self.raiz, "  O Banco da Praça  ")
        self.assertEqual(meta["id"], "o-banco-da-praca")
        self.assertFalse(meta["arquivado"])
        pasta = os.path.join(self.raiz, meta["id"])
        self.assertTrue(os.path.isdir(os.path.join(pasta, "bases")))
        self.assertTrue(os.path.isdir(os.path.join(pasta, "personagens")))
        self.assertTrue(os.path.isdir(os.path.join(pasta, "audio")))
        self.assertFalse(os.path.isdir(os.path.join(pasta, "poses")))
        self.assertFalse(os.path.isdir(os.path.join(pasta, "esqueletos")))
        self.assertFalse(os.path.isdir(os.path.join(pasta, "export")))
        self.assertFalse(os.path.exists(os.path.join(pasta, "roteiro.md.tmp")))
        with open(os.path.join(pasta, "roteiro.md"), encoding="utf-8") as f:
            rel = conferir(f.read(), pasta=pasta)
        self.assertFalse(rel["ok"])
        self.assertTrue(rel["erros"])
        self.assertEqual(projetos.listar(self.raiz)[0]["estado"], "aguardando conferência")
        self.assertEqual(projetos.criar(self.raiz, "O Banco da Praça")["id"], "o-banco-da-praca-2")
        self.assertEqual(projetos.criar(self.raiz, "!!!")["id"], "historia")
        with self.assertRaises(ValueError):
            projetos.criar(self.raiz, "   ")
        self.assertIsNone(projetos.obter(self.raiz, ".."))
        self.assertIsNone(projetos.obter(self.raiz, "nao-existe"))
        os.makedirs(os.path.join(self.raiz, "Biblioteca"))
        ids = [p["id"] for p in projetos.listar(self.raiz)]
        self.assertNotIn("Biblioteca", ids)

    def test_arquivado_sai_da_lista(self):
        meta = projetos.criar(self.raiz, "Guardada")
        caminho = os.path.join(self.raiz, meta["id"], "projeto.json")
        with open(caminho, encoding="utf-8") as f:
            dados = json.load(f)
        dados["arquivado"] = True
        with open(caminho, "w", encoding="utf-8") as f:
            json.dump(dados, f)
        self.assertEqual(projetos.listar(self.raiz), [])

    def test_banco_guarda_sem_confirmacao(self):
        meta = projetos.criar(self.raiz, "Banco")
        pasta = os.path.join(self.raiz, meta["id"])
        tocar(
            pasta,
            "personagens/nara.png",
            "bases/cena-01.png",
            "bases/cena-01-prato.png",
            "bases/cena-02.png",
            "bases/cena-02-prato.png",
        )
        rel = projetos.conferir_projeto(self.raiz, meta["id"], exemplo_banco())
        self.assertTrue(rel["ok"], rel["erros"])
        self.assertFalse(os.path.exists(os.path.join(pasta, "plano.json")))
        guardado = projetos.guardar_plano(self.raiz, meta["id"], False)
        self.assertTrue(guardado["escrito"])
        self.assertTrue(guardado["ok"])
        with open(os.path.join(pasta, "plano.json"), encoding="utf-8") as f:
            plano = json.load(f)
        self.assertEqual(plano["totais"]["poses"], 9)
        self.assertEqual(plano["totais"]["duracao_s"], 2.0)
        self.assertEqual(plano["cenas"][1]["exibicoes"], 12)
        self.assertEqual(len(plano["cenas"][0]["sequencias"][0]["poses"]), 7)
        self.assertTrue(plano["avisos"])

    def test_erro_nao_grava_alto_confirma_reescrever_apaga(self):
        meta = projetos.criar(self.raiz, "Animal")
        pasta = os.path.join(self.raiz, meta["id"])
        tocar(pasta, "personagens/nara.png", "bases/cena-01.png", "bases/cena-01-prato.png")
        ruim = montar([(1, "cabeca.giro +1", 24)], total_cena=99)
        rel = projetos.conferir_projeto(self.raiz, meta["id"], ruim)
        self.assertFalse(rel["ok"])
        self.assertIsNotNone(rel["plano"])
        negado = projetos.guardar_plano(self.raiz, meta["id"], True)
        self.assertFalse(negado["escrito"])
        self.assertFalse(negado["precisa_confirmacao"])
        self.assertFalse(os.path.exists(os.path.join(pasta, "plano.json")))
        bom = montar([(1, "desloca +10 +0", 24)], corpo="outro", risco="alto")
        rel = projetos.conferir_projeto(self.raiz, meta["id"], bom)
        self.assertTrue(rel["ok"], rel["erros"])
        sem = projetos.guardar_plano(self.raiz, meta["id"], False)
        self.assertTrue(sem["precisa_confirmacao"])
        self.assertFalse(sem["ok"])
        self.assertFalse(sem["escrito"])
        self.assertFalse(os.path.exists(os.path.join(pasta, "plano.json")))
        com = projetos.guardar_plano(self.raiz, meta["id"], True)
        self.assertTrue(com["escrito"])
        with open(os.path.join(pasta, "plano.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["cenas"][0]["risco_mao"], "alto")
        with open(os.path.join(pasta, "roteiro.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), bom)
        projetos.gravar_roteiro(self.raiz, meta["id"], bom)
        self.assertFalse(os.path.exists(os.path.join(pasta, "plano.json")))
        self.assertFalse(os.path.exists(os.path.join(pasta, "plano.json.tmp")))


class TestTela(unittest.TestCase):
    def test_arquivos_da_conferencia(self):
        with open(os.path.join(RAIZ, "static", "conferencia.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(RAIZ, "static", "conferencia.js"), encoding="utf-8") as f:
            js = f.read()
        with open(os.path.join(RAIZ, "static", "conferencia.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertIn('content="__PV_TOKEN__"', html)
        self.assertIn("Guardar plano", html)
        self.assertIn('href="/estudio"', html)
        self.assertIn("Nada é enviado ao motor.", html)
        self.assertNotIn("Enfileirar", html)
        self.assertNotIn("enfileirar", js.lower())
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("slice(", js)
        self.assertIn("/api/heartbeat", js)
        self.assertIn('body: "{}"', js)
        self.assertIn("/api/adeus", js)
        self.assertIn(
            "Ha risco alto. O roteiro nao sera alterado. Guardar o plano mesmo assim?",
            js,
        )
        self.assertIn("seq.poses", js)
        for nome, fonte in (("html", html), ("js", js), ("css", css)):
            for palavra in ("teto", "limite", "máximo", "maximo"):
                self.assertNotIn(palavra, fonte.lower(), nome)
        self.assertNotIn("gradient", css.lower())
        self.assertNotIn("#9a3b2f", css.lower())
        self.assertNotIn("purple", css.lower())


if __name__ == "__main__":
    unittest.main()
