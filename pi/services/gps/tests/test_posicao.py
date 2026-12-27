"""Testes do gps sem receptor: sentenças NMEA boas, tortas e pela metade."""

from __future__ import annotations

import unittest

try:
    import pynmea2  # noqa: F401
    import serial  # noqa: F401
except ImportError as exc:
    raise unittest.SkipTest(f"falta dependência do gps: {exc}")

from gps.main import Posicao, interpretar


def comSoma(corpo: str) -> str:
    soma = 0
    for c in corpo:
        soma ^= ord(c)
    return f"${corpo}*{soma:02X}"


GGA = comSoma("GPGGA,123519,2816.000,S,05401.000,W,1,08,0.9,300.0,M,46.9,M,,")
RMC = comSoma("GPRMC,123519,A,2816.000,S,05401.000,W,010.0,084.4,230326,003.1,W")
SEM_SINAL = comSoma("GPRMC,123519,V,,,,,,,230326,,")


class TestPosicao(unittest.TestCase):
    def testJuntaAsDuasSentencas(self):
        posicao = Posicao()
        self.assertTrue(interpretar(posicao, GGA))
        self.assertTrue(interpretar(posicao, RMC))
        payload = posicao.comoPayload()
        self.assertAlmostEqual(payload["lat"], -28.266667, places=5)
        self.assertAlmostEqual(payload["lon"], -54.016667, places=5)
        self.assertEqual((payload["satelites"], payload["velocidade_kmh"]), (8, 18.52))

    def testPerderOSinalTiraAPosicao(self):
        posicao = Posicao()
        interpretar(posicao, RMC)
        interpretar(posicao, SEM_SINAL)
        self.assertFalse(posicao.temPosicao())


class TestLixoNaSerial(unittest.TestCase):
    def testSentencaTortaNaoDerrubaNemMexeNaPosicao(self):
        for linha in (
            "$GPRMC,123519,A,4807A038,N,01131.000,E,1022.4,084.4,230394,003.1,W",
            comSoma("GPRMC,123519,A,48x7.038,N,01131.000,E,0,0,230394,003.1,W"),
            GGA.replace("2816", "2817"),  # um dígito trocado: a soma não bate
            GGA.split("*")[0],  # sem soma não dá para confiar
            GGA[:30],
            "$",
            "lixo",
        ):
            with self.subTest(linha=linha):
                posicao = Posicao()
                self.assertFalse(interpretar(posicao, linha))
                self.assertFalse(posicao.temPosicao())


if __name__ == "__main__":
    unittest.main()
