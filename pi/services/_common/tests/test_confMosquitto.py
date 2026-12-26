"""As configurações de broker do repositório sobem num Mosquitto de verdade.

Pula se não houver `mosquitto` na máquina (ou aponte com MOSQUITTO=/caminho).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

MOSQUITTO = os.environ.get("MOSQUITTO") or shutil.which("mosquitto") or shutil.which("mosquitto", path="/usr/sbin")
CONF = Path(__file__).resolve().parents[3] / "mosquitto"


@unittest.skipUnless(MOSQUITTO, "mosquitto não instalado")
class TestConfiguracao(unittest.TestCase):
    def setUp(self):
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        self.pasta = Path(temporaria.name)
        (self.pasta / "conf.d").mkdir()
        (self.pasta / "dados").mkdir()

    def adaptar(self, texto: str) -> str:
        """Troca só caminhos e porta, que dependem da máquina."""
        dados = f"{self.pasta}/dados/"
        return (
            texto.replace("/var/lib/mosquitto/", dados)
            .replace("/mosquitto/data/", dados)
            .replace("/mosquitto/config/conf.d", f"{self.pasta}/conf.d")
            .replace("listener 1883", "listener 18841")
            .replace("SUBSTITUA_VM_HOST:1883", "127.0.0.1:18842")
        )

    def sobe(self, principal: str) -> None:
        arquivo = self.pasta / "mosquitto.conf"
        arquivo.write_text(self.adaptar(principal))
        broker = subprocess.Popen(
            [MOSQUITTO, "-c", str(arquivo)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        time.sleep(1.0)
        caiu = broker.poll() is not None
        broker.terminate()
        saida, _ = broker.communicate(timeout=10)
        self.assertFalse(caiu, saida)

    def incluir(self, origem: str, nome: str) -> None:
        (self.pasta / "conf.d" / nome).write_text(self.adaptar((CONF / origem).read_text()))

    def testExemploDoAptSomaComAConfiguracaoDoDebian(self):
        self.incluir("apt/robo.conf.example", "robo.conf")
        self.incluir("config/conf.d/bridge.conf.example", "bridge.conf")
        # O /etc/mosquitto/mosquitto.conf que o pacote do Debian instala.
        self.sobe(
            "persistence true\npersistence_location /var/lib/mosquitto/\n"
            f"include_dir {self.pasta}/conf.d\n"
        )

    def testConfiguracaoDoContainer(self):
        self.incluir("config/conf.d/bridge.conf.example", "bridge.conf")
        self.sobe((CONF / "config" / "mosquitto.conf").read_text())


if __name__ == "__main__":
    unittest.main()
