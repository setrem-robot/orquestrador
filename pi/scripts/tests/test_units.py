"""Memória nas units: teto para os serviços leves, nunca para os motores."""

from __future__ import annotations

import unittest
from pathlib import Path

SYSTEMD = Path(__file__).resolve().parents[2] / "systemd"


def servico(nome: str) -> dict[str, str]:
    linhas = (SYSTEMD / nome).read_text().split("[Service]")[1].split("[Install]")[0]
    return dict(l.split("=", 1) for l in linhas.splitlines() if "=" in l and l[0] != "#")


class TestMemoria(unittest.TestCase):
    def testServicosLevesTemTeto(self):
        for nome in ("orquestrador", "gps", "wifi", "telemetria"):
            with self.subTest(nome=nome):
                unit = servico(f"robo-{nome}.service")
                self.assertEqual(unit["MemoryMax"], "256M")
                self.assertEqual(unit["MemorySwapMax"], "0")

    def testMotoresNaoTemTetoESaoOsUltimosAMorrer(self):
        unit = servico("robo-motores.service")
        self.assertFalse([c for c in unit if c.startswith("Memory")])
        self.assertEqual(unit["OOMScoreAdjust"], "-900")


if __name__ == "__main__":
    unittest.main()
