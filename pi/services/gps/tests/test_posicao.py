"""Testes do gps sem receptor: sentenças NMEA boas, tortas e pela metade."""

from __future__ import annotations

import unittest
from unittest import mock

try:
    import pynmea2  # noqa: F401
    import serial  # noqa: F401
except ImportError as exc:
    raise unittest.SkipTest(f"falta dependência do gps: {exc}")

from gps import main as modulo
from gps.main import Posicao, interpretar
from roboCommon import topics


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


class SerialFalsa:
    """Entrega uma linha por segundo de um relógio de mentira; "" é silêncio."""

    def __init__(self, linhas):
        self.linhas = list(linhas)
        self.agora = 100.0

    def readline(self) -> bytes:
        self.agora += 1
        linha = self.linhas.pop(0)
        modulo.parar = not self.linhas
        if isinstance(linha, Exception):
            raise linha
        return linha.encode()

    def close(self) -> None:
        pass


class TestSemSinal(unittest.TestCase):
    def rodar(self, *linhas) -> list[dict]:
        """O que o serviço publicou em robo/gps/posicao, em ordem."""
        porta = SerialFalsa(linhas)
        with (
            mock.patch.object(modulo, "parar", False),
            mock.patch.object(modulo, "MqttService") as Mqtt,
            mock.patch.object(modulo, "abrirSerial", return_value=porta),
            mock.patch.object(modulo.signal, "signal"),
            mock.patch.object(modulo.time, "monotonic", lambda: porta.agora),
            mock.patch.object(modulo.time, "time", lambda: porta.agora),
        ):
            modulo.main()
        chamadas = Mqtt.return_value.publishJson.call_args_list
        posicoes = [c for c in chamadas if c.args[0] == topics.GPS_POSICAO]
        self.assertTrue(all(c.kwargs["retain"] for c in posicoes))
        return [c.args[1] for c in posicoes]

    def testAoLigarNaoValeAPosicaoDaVezPassada(self):
        self.assertEqual([p["fix"] for p in self.rodar("", "")], [False])

    def testPerderOSinalAvisaUmaVezEVoltaQuandoVolta(self):
        saida = self.rodar(RMC, SEM_SINAL, SEM_SINAL, SEM_SINAL, RMC, RMC)
        self.assertEqual([p["fix"] for p in saida], [False, True, False, True, True, False])
        perdeu = saida[2]
        # A coordenada continua lá, como última conhecida; a velocidade, não.
        self.assertAlmostEqual(perdeu["lat"], -28.266667, places=5)
        self.assertIsNone(perdeu["velocidade_kmh"])

    def testReceptorMudoPerdeOSinal(self):
        saida = self.rodar(GGA, *[""] * 10)
        self.assertEqual([p["fix"] for p in saida], [False, True, False])
        self.assertIsNone(saida[-1]["satelites"])
        # Posição no segundo 101; o aviso sai após 5 s calado, e não ao parar (111).
        self.assertEqual([p["ts"] for p in saida], [100, 101, 107])

    def testFalhaCurtaNaoPerdeOSinal(self):
        saida = self.rodar(GGA, "", "", GGA, GGA)
        self.assertEqual([p["fix"] for p in saida], [False, True, True, True, False])

    def testSerialArrancadaPerdeOSinal(self):
        saida = self.rodar(GGA, OSError("sumiu"), "", "")
        self.assertEqual([p["fix"] for p in saida], [False, True, False])
        # Na hora em que a serial some, e não ao parar (104).
        self.assertEqual([p["ts"] for p in saida], [100, 101, 102])


if __name__ == "__main__":
    unittest.main()
