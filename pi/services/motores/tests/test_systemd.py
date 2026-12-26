"""O aviso ao systemd, que mata o serviço se o laço dos motores travar."""

from __future__ import annotations

import os
import socket
import tempfile
import unittest
from unittest import mock

from motores.main import avisarSystemd


class TestAviso(unittest.TestCase):
    def testChegaNoSoqueteDoSystemd(self):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "notify")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as ouvinte:
                ouvinte.bind(caminho)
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


if __name__ == "__main__":
    unittest.main()
