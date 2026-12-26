"""O acionamento real com os pinos de mentira do gpiozero.

O que se prova aqui é a parada: ela tem que acontecer mesmo que o GPIO falhe
no meio dela. Precisa do pacote `gpiozero`; não precisa de Raspberry Pi.
"""

from __future__ import annotations

import unittest

try:
    from gpiozero import Device
    from gpiozero.pins.mock import MockFactory, MockPWMPin
except ImportError:
    raise unittest.SkipTest("gpiozero não instalado")

from motores.acionamento import AcionamentoStepper
from motores.cinematica import Velocidades
from motores.main import ServicoMotores
from motores.vigia import Vigia


class PinoQueFalha(MockPWMPin):
    """Falha as próximas `falhas` escritas no pino, e depois volta ao normal."""

    falhas = 0

    def _set_state(self, value):
        if self.falhas > 0:
            self.falhas -= 1
            raise RuntimeError("o lgpio recusou a escrita")
        super()._set_state(value)


class TestParada(unittest.TestCase):
    def setUp(self):
        Device.pin_factory = MockFactory(pin_class=PinoQueFalha)
        self.motores = AcionamentoStepper()
        self.servico = ServicoMotores(self.motores, Vigia(1.0), aceleracao=0.0)
        self.servico.receber({"acao": "frente", "velocidade": 60}, 1.0)
        self.servico.tick(0.05, 1.05)
        self.assertTrue(self.andando())

    def tearDown(self):
        self.motores.fechar()
        Device.pin_factory = None

    def andando(self) -> bool:
        m = self.motores
        pulsando = m.stepEsq.value > 0 or m.stepDir.value > 0
        energizado = m.enEsq.value == 0 or m.enDir.value == 0
        return pulsando or energizado

    def pinos(self):
        m = self.motores
        return {"stepEsq": m.stepEsq, "stepDir": m.stepDir, "enEsq": m.enEsq, "enDir": m.enDir}

    def testPararNormalmente(self):
        self.servico.receber({"acao": "parar"}, 1.1)
        self.assertFalse(self.andando())

    def testFalhaDeUmPinoNaoImpedeOsOutrosDePararem(self):
        for nome, pino in self.pinos().items():
            with self.subTest(pino=nome):
                self.motores.aplicar(Velocidades(0.6, 0.6))
                pino.pin.falhas = 1
                with self.assertRaises(RuntimeError):
                    self.motores.aplicar(Velocidades())
                for outro, dispositivo in self.pinos().items():
                    if outro != nome:
                        parado = 1 if outro.startswith("en") else 0
                        self.assertEqual(dispositivo.value, parado, outro)

    def testOLacoRepeteAParadaQueFalhou(self):
        # O paho engole a exceção do comando; quem insiste é o laço.
        self.motores.stepEsq.pin.falhas = 1
        with self.assertRaises(RuntimeError):
            self.servico.receber({"acao": "parar"}, 1.1)
        self.servico.tick(0.05, 1.15)
        self.assertFalse(self.andando())

    def testEncerrarSoltaOsPinosMesmoComFalha(self):
        self.motores.stepEsq.pin.falhas = 1
        with self.assertRaises(RuntimeError):
            self.servico.encerrar()
        self.assertTrue(self.motores.stepEsq.closed)


if __name__ == "__main__":
    unittest.main()
