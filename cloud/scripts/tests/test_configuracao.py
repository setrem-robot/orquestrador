"""O que os arquivos de configuração prometem, conferido contra o repositório.

    cd cloud/scripts && python -m unittest discover -s tests
"""

from __future__ import annotations

import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]


class TestBanco(unittest.TestCase):
    def testComposeNaoEscondeOsScriptsDaImagem(self):
        compose = (RAIZ / "cloud/docker-compose.yml").read_text()
        self.assertNotRegex(compose, r":/docker-entrypoint-initdb\.d(:|\s)")
        for arquivo in (RAIZ / "cloud/timescaledb/init").iterdir():
            self.assertIn(f"/docker-entrypoint-initdb.d/{arquivo.name}:ro", compose)


if __name__ == "__main__":
    unittest.main()
