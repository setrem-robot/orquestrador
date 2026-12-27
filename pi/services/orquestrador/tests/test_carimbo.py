"""O roteador leva adiante a hora em que o comando nasceu (AT-04)."""

from __future__ import annotations

import time
import unittest

from orquestrador.main import aoReceberComando
from test_registro import MqttFalso


class TestCarimbo(unittest.TestCase):
    def rotear(self, comando) -> dict:
        mqttSvc = MqttFalso()
        aoReceberComando(mqttSvc, "robo/comando/entrada", comando)
        return mqttSvc.publicado[0][1]

    def testRepassaOCarimboDaPonte(self):
        self.assertEqual(self.rotear({"cmd": "F", "recebido_em": 12.5})["recebido_em"], 12.5)

    def testCarimbaNaChegadaQuandoAPonteNaoCarimbou(self):
        antes = time.monotonic()
        carimbo = self.rotear({"cmd": "F"})["recebido_em"]
        self.assertTrue(antes <= carimbo <= time.monotonic())

    def testSoOsMotoresRecebemOCarimbo(self):
        self.assertNotIn("recebido_em", self.rotear({"tipo": "voz", "texto": "oi"}))


if __name__ == "__main__":
    unittest.main()
