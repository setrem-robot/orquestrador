"""install.sh com `sudo`, `systemctl`, `id` e `python3` de mentira.

Nada é instalado: o que se confere é a unit que seria gravada e o que seria
pedido ao systemd.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PI = Path(__file__).resolve().parents[2]

SUDO = """#!/bin/bash
echo "sudo $*" >> "$REGISTRO"
if [ "$1" = tee ]; then cat > "$UNITS/$(basename "$2")"; fi
"""
PYTHON = """#!/bin/bash
echo "python3 $*" >> "$REGISTRO"
if [ "$1" = -c ]; then exit "${SEM_LGPIO:-0}"; fi
venv="${@: -1}"
mkdir -p "$venv/bin"
printf '#!/bin/bash\\necho "pip $*" >> "$REGISTRO"\\n' > "$venv/bin/pip"
chmod +x "$venv/bin/pip"
"""


class TestInstall(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.pi = self.raiz / "pi"
        for nome in ("scripts", "systemd"):
            shutil.copytree(PI / nome, self.pi / nome)
        self.units = self.raiz / "units"
        self.units.mkdir()
        falsos = self.raiz / "bin"
        falsos.mkdir()
        for nome, texto in (
            ("sudo", SUDO),
            ("python3", PYTHON),
            ("systemctl", "#!/bin/bash\n"),
            ("id", "#!/bin/bash\necho atlas\n"),
        ):
            (falsos / nome).write_text(texto)
            (falsos / nome).chmod(0o755)
        self.registro = self.raiz / "registro"
        self.registro.touch()
        self.ambiente = {
            **os.environ,
            "PATH": f"{falsos}:{os.environ['PATH']}",
            "REGISTRO": str(self.registro),
            "UNITS": str(self.units),
        }
        self.ambiente.pop("SUDO_USER", None)

    def rodar(self, *args: str, **ambiente: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(self.pi / "scripts" / "install.sh"), *args],
            env={**self.ambiente, **ambiente}, capture_output=True, text=True, check=False,
        )

    def testUnitSaiComOUsuarioEOCaminhoDaMaquina(self):
        saida = self.rodar()
        self.assertEqual(saida.returncode, 0, saida.stderr)
        self.assertEqual(len(list(self.units.iterdir())), 5)
        for unit in self.units.iterdir():
            texto = unit.read_text()
            valendo = [l for l in texto.splitlines() if not l.startswith("#")]
            usuario = "root" if unit.name in ("robo-motores.service", "robo-wifi.service") else "atlas"
            self.assertIn(f"User={usuario}", valendo, unit.name)
            self.assertNotIn("/home/setrem", "\n".join(valendo), unit.name)

    def testSoInstalaOQueFoiPedido(self):
        self.assertEqual(self.rodar("orquestrador", "motores").returncode, 0)
        self.assertEqual(
            {u.name for u in self.units.iterdir()},
            {"robo-orquestrador.service", "robo-motores.service"},
        )
        self.assertNotIn("telemetria", self.registro.read_text())

    def testServicoQueJaRodavaEReiniciado(self):
        self.rodar("telemetria")
        self.assertIn("sudo systemctl restart robo-telemetria", self.registro.read_text())

    def testNomeErradoNaoInstalaNada(self):
        self.assertNotEqual(self.rodar("motor").returncode, 0)
        self.assertEqual(self.registro.read_text(), "")

    def testSemLgpioParaAntesDeMexerEmQualquerCoisa(self):
        saida = self.rodar(SEM_LGPIO="1")
        self.assertNotEqual(saida.returncode, 0)
        self.assertIn("python3-lgpio", saida.stderr)
        self.assertEqual(list(self.units.iterdir()), [])
        self.assertFalse((self.pi / ".venv").exists())

    def testVenvEnxergaOLgpioDoSistema(self):
        self.rodar()
        self.assertIn("--system-site-packages", self.registro.read_text())


if __name__ == "__main__":
    unittest.main()
