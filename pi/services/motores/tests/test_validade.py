"""Comando velho não move o robô (AT-04).

Com o broker fora do ar, o cliente MQTT da ponte guarda os comandos e os entrega
todos quando ele volta. "Frente" de 15 segundos atrás não é mais o que alguém
quer; "parar" continua valendo com qualquer idade.
"""

from __future__ import annotations

import unittest

from motores.acionamento import AcionamentoSimulado
from motores.main import ServicoMotores
from motores.vigia import Vigia


class TestValidade(unittest.TestCase):
    def setUp(self):
        self.motores = AcionamentoSimulado()
        self.servico = ServicoMotores(self.motores, Vigia(1.0), aceleracao=0.0)

    def mandar(self, agora: float, **comando) -> None:
        self.servico.receber(comando, agora)
        self.servico.tick(0.05, agora + 0.01)

    def testComandoNovoMove(self):
        self.mandar(10.0, acao="frente", recebido_em=9.9)
        self.assertFalse(self.motores.atual.parado)

    def testComandoVelhoNaoMove(self):
        self.mandar(25.0, acao="frente", recebido_em=10.0)
        self.assertEqual(self.motores.historico, [])

    def testComandoVelhoNaoRenovaOMovimentoEmCurso(self):
        self.mandar(10.0, acao="frente", recebido_em=10.0)
        self.mandar(10.9, acao="frente", recebido_em=5.0)
        self.servico.tick(0.05, 11.1)
        self.assertTrue(self.motores.atual.parado)

    def testOVigiaContaDaOrigemENaoDaChegada(self):
        self.mandar(10.0, acao="frente", recebido_em=9.5)
        self.servico.tick(0.05, 10.6)
        self.assertTrue(self.motores.atual.parado)

    def testPararVelhoContinuaValendo(self):
        self.mandar(10.0, acao="frente", recebido_em=10.0)
        self.servico.receber({"acao": "parar", "recebido_em": 1.0}, 10.1)
        self.assertTrue(self.motores.atual.parado)

    def testSemCarimboValeAChegada(self):
        # Ponte ou roteador antigos não carimbam: tudo funciona como antes.
        self.mandar(10.0, acao="frente")
        self.assertFalse(self.motores.atual.parado)

    def testCarimboImpossivelNaoMove(self):
        # Do futuro (o relógio recomeça a cada boot) ou que nem é número.
        for carimbo in (99.0, float("nan"), "ontem", None, []):
            with self.subTest(carimbo=carimbo):
                self.mandar(10.0, acao="frente", recebido_em=carimbo)
                self.assertEqual(self.motores.historico, [])


if __name__ == "__main__":
    unittest.main()
