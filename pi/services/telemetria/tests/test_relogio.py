"""O Pi liga com a hora do último desligamento; a medida não pode sair com ela."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from telemetria import main as modulo

HORA_CERTA = 1_800_000_000.0
ATRASO = 86_400.0  # um dia desligado


class Relogio:
    """Meio segundo por volta do laço; o NTP acerta a hora na volta pedida."""

    def __init__(self, acertaEm: float | None, duracao: float):
        self.acertaEm = acertaEm
        self.duracao = duracao
        self.mono = 0.0

    def certo(self) -> bool:
        return self.acertaEm is not None and self.mono >= self.acertaEm

    def time(self) -> float:
        return HORA_CERTA + self.mono - (0 if self.certo() else ATRASO)

    def sleep(self, segundos: float) -> None:
        self.mono += segundos
        modulo.parar = self.mono >= self.duracao


class TestRelogio(unittest.TestCase):
    def rodar(self, acertaEm: float | None, duracao: float, espera: float = 600):
        """[(instante da publicação, payload)] do tópico de saúde."""
        relogio = Relogio(acertaEm, duracao)
        saida = []

        def publicar(topico, payload, **_):
            if topico == modulo.TOPICO:
                saida.append((relogio.mono, dict(payload)))

        with (
            mock.patch.object(modulo, "parar", False),
            mock.patch.object(modulo, "MqttService") as Mqtt,
            mock.patch.object(modulo.signal, "signal"),
            mock.patch.object(modulo, "vcgencmd", return_value=""),
            mock.patch.object(modulo, "INTERVALO_S", 30.0),
            mock.patch.object(modulo, "ESPERA_RELOGIO_S", espera),
            mock.patch.object(modulo, "relogioCerto", relogio.certo),
            mock.patch.object(modulo.time, "time", relogio.time),
            mock.patch.object(modulo.time, "monotonic", lambda: relogio.mono),
            mock.patch.object(modulo.time, "sleep", relogio.sleep),
        ):
            Mqtt.return_value.publishJson.side_effect = publicar
            modulo.main()
        return saida

    def testMedidaDeAntesDoNtpSaiComAHoraEmQueFoiFeita(self):
        saida = self.rodar(acertaEm=70, duracao=100)
        self.assertEqual([p["ts"] - HORA_CERTA for _, p in saida], [0, 30, 60, 90])
        self.assertEqual([quando for quando, _ in saida], [70, 70, 70, 90])
        self.assertFalse(any("ts_confirmado" in p for _, p in saida))

    def testRelogioJaCertoNaoEspera(self):
        saida = self.rodar(acertaEm=0, duracao=40)
        self.assertEqual([quando for quando, _ in saida], [0, 30])

    def testSemRedeSaiNoPrazoEAvisaQueAHoraNaoFoiConfirmada(self):
        saida = self.rodar(acertaEm=None, duracao=100, espera=50)
        self.assertEqual([quando for quando, _ in saida], [50, 50, 60, 90])
        self.assertTrue(all(p["ts_confirmado"] is False for _, p in saida))
        self.assertEqual([p["ts"] - HORA_CERTA + ATRASO for _, p in saida], [0, 30, 60, 90])

    def testNtpDepoisDoPrazoVoltaAoNormal(self):
        saida = self.rodar(acertaEm=70, duracao=100, espera=50)
        self.assertNotIn("ts_confirmado", saida[-1][1])
        self.assertEqual(saida[-1][1]["ts"], HORA_CERTA + 90)

    def testPararNoMeioDaEsperaNaoPerdeMedida(self):
        self.assertEqual(len(self.rodar(acertaEm=None, duracao=40)), 2)


class TestRelogioCerto(unittest.TestCase):
    def testPeloSinalDoTimesyncd(self):
        with tempfile.TemporaryDirectory() as pasta:
            with mock.patch.object(modulo, "TIMESYNC", pasta):
                self.assertFalse(modulo.relogioCerto())
                open(os.path.join(pasta, "synchronized"), "w").close()
                self.assertTrue(modulo.relogioCerto())

    def testSemTimesyncdNaoHaOQueEsperar(self):
        with mock.patch.object(modulo, "TIMESYNC", "/nao/existe"):
            self.assertTrue(modulo.relogioCerto())


if __name__ == "__main__":
    unittest.main()
