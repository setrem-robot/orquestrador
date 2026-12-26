"""O aviso ao systemd, que mata o serviço se o laço dos motores travar."""

from __future__ import annotations

import os
import socket
import tempfile
import unittest
from unittest import mock

from motores import main as modulo
from motores.main import avisarSystemd


class TestAviso(unittest.TestCase):
    def testChegaNoSoqueteDoSystemd(self):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "notify")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as ouvinte:
                ouvinte.bind(caminho)
                ouvinte.settimeout(2)
                with mock.patch.dict(os.environ, NOTIFY_SOCKET=caminho):
                    avisarSystemd("WATCHDOG=1")
                self.assertEqual(ouvinte.recv(64), b"WATCHDOG=1")

    def testForaDoSystemdNaoFazNada(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("NOTIFY_SOCKET", None)
            avisarSystemd("READY=1")

    def testSoqueteQueSumiuNaoDerrubaOLaco(self):
        with mock.patch.dict(os.environ, NOTIFY_SOCKET="/nao/existe"):
            avisarSystemd("WATCHDOG=1")


class TestLaco(unittest.TestCase):
    def testAvisaOWatchdogACadaVolta(self):
        # Sem este aviso, o systemd mata o serviço saudável a cada 3 s.
        avisos: list[str] = []
        voltas = 0

        def dormir(_segundos: float) -> None:
            nonlocal voltas
            voltas += 1
            self.assertEqual(avisos.count("WATCHDOG=1"), voltas)
            modulo.parar = voltas == 3

        with (
            mock.patch.object(modulo, "parar", False),
            mock.patch.object(modulo, "BACKEND", "simulado"),
            mock.patch.object(modulo, "MqttService"),
            mock.patch.object(modulo.signal, "signal"),
            mock.patch.object(modulo, "avisarSystemd", avisos.append),
            mock.patch.object(modulo.time, "sleep", dormir),
        ):
            modulo.main()

        self.assertEqual(avisos, ["READY=1"] + ["WATCHDOG=1"] * 3)


if __name__ == "__main__":
    unittest.main()
