"""gen-mosquitto-passwd.sh com um `docker` de mentira.

O `mosquitto_passwd` falso guarda "usuario:senha" e, como o de verdade, zera o
arquivo quando recebe `-c`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "gen-mosquitto-passwd.sh"

DOCKER = """#!/bin/bash
echo "$*" >> "$PASSWD.chamadas"
if [[ " $* " == *" chmod "* ]]; then exit 0; fi
arquivo="$PASSWD"; usuario="${@: -2:1}"; senha="${@: -1}"
if [[ " $* " == *" -c "* ]]; then : > "$arquivo"; fi
[ -f "$arquivo" ] || { echo "sem arquivo e sem -c" >&2; exit 1; }
sed -i "/^$usuario:/d" "$arquivo"
echo "$usuario:$senha" >> "$arquivo"
"""


class TestSenhaDoBroker(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        raiz = Path(pasta.name)
        (raiz / "scripts").mkdir()
        shutil.copy(SCRIPT, raiz / "scripts")
        (raiz / "bin").mkdir()
        (raiz / "bin" / "docker").write_text(DOCKER)
        (raiz / "bin" / "docker").chmod(0o755)
        # O arquivo é do root do contêiner: aqui fora, chmod nele é recusado.
        (raiz / "bin" / "chmod").write_text("#!/bin/bash\nexit 1\n")
        (raiz / "bin" / "chmod").chmod(0o755)
        self.script = raiz / "scripts" / SCRIPT.name
        self.passwd = raiz / "cloud" / "mosquitto" / "config" / "passwd"
        self.ambiente = {
            **os.environ,
            "PATH": f"{raiz / 'bin'}:{os.environ['PATH']}",
            "PASSWD": str(self.passwd),
        }

    def rodar(self, usuario: str, senha: str) -> list[str]:
        subprocess.run(
            ["bash", str(self.script), usuario, senha],
            env=self.ambiente, capture_output=True, text=True, check=True,
        )
        return sorted(self.passwd.read_text().split())

    def testPrimeiroUsuarioCriaOArquivo(self):
        self.assertEqual(self.rodar("robo", "a"), ["robo:a"])

    def testSegundoUsuarioNaoApagaOPrimeiro(self):
        self.rodar("robo", "a")
        self.assertEqual(self.rodar("ingestor", "b"), ["ingestor:b", "robo:a"])

    def testMesmoUsuarioTrocaSoASenhaDele(self):
        self.rodar("robo", "a")
        self.rodar("ingestor", "b")
        self.assertEqual(self.rodar("robo", "c"), ["ingestor:b", "robo:c"])

    def testPermissaoEDadaPeloConteiner(self):
        self.rodar("robo", "a")
        chamadas = Path(f"{self.passwd}.chamadas").read_text()
        self.assertIn("chmod 644 /cfg/passwd", chamadas)


if __name__ == "__main__":
    unittest.main()
