# -*- coding: utf-8 -*-
"""Logica da pose, sem GPU e sem o projeto real."""
import math
import os
import tempfile
import unittest

import numpy as np
from PIL import Image

from app import colagem, esqueleto
from app import workflow_pose as wf
from app.prova_pose import primeira_pose


def _pessoa():
    corpo = np.zeros((18, 3), dtype=np.float64)
    corpo[1] = (100, 200, 0.9)   # pescoco
    corpo[0] = (100, 120, 0.9)   # nariz, acima
    corpo[2] = (70, 210, 0.9)    # ombro direito
    corpo[3] = (50, 100, 0.9)    # cotovelo direito
    corpo[4] = (50, 140, 0.9)    # pulso direito
    corpo[5] = (130, 210, 0.9)
    corpo[8] = (90, 320, 0.9)
    corpo[11] = (120, 320, 0.9)
    corpo[14] = (95, 115, 0.9)
    corpo[15] = (105, 115, 0.9)
    corpo[16] = (85, 125, 0.9)
    corpo[17] = (115, 125, 0.9)
    face = np.zeros((70, 3), dtype=np.float64)
    face[0] = (100, 110, 0.8)
    mao = np.zeros((21, 3), dtype=np.float64)
    mao[0] = (50, 140, 0.8)
    mao[8] = (40, 150, 0.8)
    return {
        "pose_keypoints_2d": esqueleto.gravar(corpo),
        "face_keypoints_2d": esqueleto.gravar(face),
        "hand_right_keypoints_2d": esqueleto.gravar(mao),
        "hand_left_keypoints_2d": [0.0] * 63,
        "foot_keypoints_2d": [0.0] * 18,
    }


def _dist(pessoa, i, j):
    c = esqueleto.pontos(pessoa["pose_keypoints_2d"])
    return math.hypot(c[i, 0] - c[j, 0], c[i, 1] - c[j, 1])


class TestGiro(unittest.TestCase):
    def test_igual_nao_move(self):
        p = _pessoa()
        q = esqueleto.aplicar_deslocamento(p, "igual")
        np.testing.assert_allclose(q["pose_keypoints_2d"], p["pose_keypoints_2d"])

    def test_inclina_conserva_comprimento_e_vai_para_a_direita(self):
        p = _pessoa()
        antes = _dist(p, 0, 1)
        q = esqueleto.aplicar_deslocamento(p, "cabeca.inclina +5")
        self.assertAlmostEqual(_dist(q, 0, 1), antes, places=6)
        nariz = esqueleto.pontos(q["pose_keypoints_2d"])[0]
        self.assertGreater(nariz[0], 100)
        face = esqueleto.pontos(q["face_keypoints_2d"])[0]
        self.assertAlmostEqual(math.hypot(face[0] - 100, face[1] - 200), 90, places=4)

    def test_noventa_graus_horario(self):
        p = _pessoa()
        q = esqueleto.aplicar_deslocamento(p, "cabeca.inclina +90")
        nariz = esqueleto.pontos(q["pose_keypoints_2d"])[0]
        self.assertAlmostEqual(nariz[0], 180, places=4)
        self.assertAlmostEqual(nariz[1], 200, places=4)
        self.assertAlmostEqual(_dist(q, 0, 1), 80, places=4)

    def test_cotovelo_conserva_o_antebraco_e_a_mao(self):
        p = _pessoa()
        antes = _dist(p, 4, 3)
        q = esqueleto.aplicar_deslocamento(p, "braco_dir.cotovelo +90")
        self.assertAlmostEqual(_dist(q, 4, 3), antes, places=4)
        pulso = esqueleto.pontos(q["pose_keypoints_2d"])[4]
        self.assertAlmostEqual(pulso[0], 10, places=4)
        self.assertAlmostEqual(pulso[1], 100, places=4)
        mao = esqueleto.pontos(q["hand_right_keypoints_2d"])[0]
        self.assertAlmostEqual(mao[0], pulso[0], places=4)
        cotovelo = esqueleto.pontos(q["pose_keypoints_2d"])[3]
        self.assertAlmostEqual(cotovelo[0], 50, places=4)

    def test_confianca_baixa(self):
        p = _pessoa()
        corpo = esqueleto.pontos(p["pose_keypoints_2d"])
        for i in (1, 2, 5, 8, 11):
            corpo[i, 2] = 0.1
        p["pose_keypoints_2d"] = esqueleto.gravar(corpo)
        with self.assertRaises(esqueleto.EsqueletoSemConfianca) as ctx:
            esqueleto.exigir_confianca(p)
        self.assertEqual(str(ctx.exception), "esqueleto sem confiança")

    def test_caixa_multiplo_de_8(self):
        c = esqueleto.caixa((10, 10, 50, 80), (40, 20, 90, 100), 200, 200)
        self.assertEqual(c[2] % 8, 0)
        self.assertEqual(c[3] % 8, 0)
        self.assertGreaterEqual(c[0], 0)
        self.assertGreaterEqual(c[1], 0)
        self.assertLessEqual(c[0] + c[2], 200)
        self.assertLessEqual(c[1] + c[3], 200)

    def test_tamanho_cabe_em_512_por_768(self):
        self.assertEqual(wf.tamanho_trabalho(600, 1500), (304, 768))
        self.assertEqual(wf.tamanho_trabalho(100, 100, 512, 512), (96, 96))


class TestColagem(unittest.TestCase):
    def test_fora_da_mascara_e_zero(self):
        prato = Image.new("RGB", (48, 36), (10, 20, 30))
        recorte = Image.new("RGB", (12, 10), (200, 0, 0))
        alfa = np.zeros((10, 12), dtype=np.float32)
        alfa[2:8, 2:9] = 1.0
        colada, zona = colagem.compor(prato, recorte, alfa, 8, 6, dilatacao=2)
        self.assertTrue(zona.any())
        self.assertFalse(zona[0, 0])
        self.assertEqual(colada.getpixel((0, 0)), (10, 20, 30))
        with tempfile.TemporaryDirectory() as tmp:
            pp = os.path.join(tmp, "prato.png")
            po = os.path.join(tmp, "pose.png")
            pm = os.path.join(tmp, "mascara.png")
            prato.save(pp, "PNG")
            colada.save(po, "PNG")
            colagem.gravar_zona(zona, pm)
            self.assertEqual(colagem.teste_pixel(pp, po, pm), 0)
            dentro = np.array(colada)
            self.assertGreater(int(dentro[zona].max()), 30)


class TestEscolha(unittest.TestCase):
    def test_primeira_humanoide_que_gera(self):
        plano = {
            "cenas": [{
                "numero": 1,
                "base": "bases/a.png",
                "prato": "bases/a-prato.png",
                "sequencias": [
                    {
                        "numero": "1.1",
                        "corpo": "outro",
                        "personagem": "Bicho",
                        "poses": [{"indice": 1, "deslocamento": "gira +5", "gera": True}],
                    },
                    {
                        "numero": "1.2",
                        "corpo": "humanoide",
                        "personagem": "Pessoa",
                        "poses": [
                            {"indice": 1, "deslocamento": "igual", "gera": False},
                            {"indice": 2, "deslocamento": "cabeca.inclina +5", "gera": True},
                        ],
                    },
                ],
            }],
            "personagens": [
                {"nome": "Pessoa", "mestre": "personagens/pessoa.png", "corpo": "humanoide"},
            ],
        }
        esc = primeira_pose(plano)
        self.assertEqual(esc["id"], "c01-s02-p002")
        self.assertEqual(esc["pose"]["deslocamento"], "cabeca.inclina +5")
        self.assertEqual(esc["anterior"]["deslocamento"], "igual")
        self.assertEqual(esc["sequencia"]["personagem"], "Pessoa")


class TestGrafo(unittest.TestCase):
    def test_passe_b_trava_os_numeros(self):
        g = wf.grafo_passe_b(
            "recorte.png", "palito.png", "mascara.png", "mestre.png",
            "head tilted", wf.NEGATIVO_PADRAO, 451002, 0.30, "pv",
        )
        tipos = wf.nos_de(g)
        self.assertIn("IPAdapterAdvanced", tipos)
        self.assertIn("ControlNetApplyAdvanced", tipos)
        self.assertNotIn("VAEEncodeForInpaint", tipos)
        self.assertNotIn("ImageCompositeMasked", tipos)
        sampler = [n for n in g.values() if n["class_type"] == "KSampler"][0]["inputs"]
        self.assertEqual(sampler["steps"], 20)
        self.assertEqual(sampler["cfg"], 6.5)
        self.assertEqual(sampler["sampler_name"], "dpmpp_2m")
        self.assertEqual(sampler["scheduler"], "karras")
        self.assertEqual(sampler["denoise"], 0.30)
        self.assertEqual(sampler["seed"], 451002)
        cn = [n for n in g.values() if n["class_type"] == "ControlNetApplyAdvanced"][0]["inputs"]
        self.assertEqual(cn["strength"], 1.0)
        self.assertEqual(cn["end_percent"], 0.70)
        self.assertEqual(cn["image"], ["10", 0])
        ip = [n for n in g.values() if n["class_type"] == "IPAdapterAdvanced"][0]["inputs"]
        self.assertEqual(ip["weight"], 0.70)
        self.assertEqual(ip["image"], ["6", 0])
        self.assertEqual(g["6"]["inputs"]["image"], "mestre.png")
        self.assertEqual(g["9"]["inputs"]["image"], "recorte.png")

    def test_passe_a_e_o_sdpose(self):
        g = wf.grafo_passe_a("quadro.png")
        self.assertEqual(g["1"]["inputs"]["ckpt_name"], wf.CKPT_SDPOSE)
        self.assertEqual(g["3"]["class_type"], "SDPoseKeypointExtractor")
        self.assertEqual(g["4"]["class_type"], "PreviewAny")

    def test_prato_nao_usa_o_inpaint_de_9_canais(self):
        g = wf.grafo_prato("c.png", "m.png", "landscape", "person", 7, "pv")
        tipos = set(wf.nos_de(g))
        self.assertNotIn("VAEEncodeForInpaint", tipos)
        self.assertNotIn("ControlNetLoader", tipos)
        self.assertNotIn("IPAdapterAdvanced", tipos)
        sampler = [n for n in g.values() if n["class_type"] == "KSampler"][0]["inputs"]
        self.assertEqual(sampler["denoise"], 1.0)
        self.assertEqual(g["1"]["inputs"]["ckpt_name"], wf.CKPT_SD15)


if __name__ == "__main__":
    unittest.main()
