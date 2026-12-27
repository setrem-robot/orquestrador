"""O que os arquivos de configuração prometem, conferido contra o repositório.

    cd cloud/scripts && python -m unittest discover -s tests
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]


class TestCspDoSite(unittest.TestCase):
    def setUp(self) -> None:
        caddyfile = (RAIZ / "cloud/caddy/Caddyfile").read_text()
        csp = re.search(r'Content-Security-Policy "([^"]+)"', caddyfile)
        self.assertIsNotNone(csp, "o site sai sem CSP")
        self.csp = {d.split()[0]: d.split()[1:] for d in csp[1].split(";")}
        self.paginas = {p: p.read_text() for p in (RAIZ / "site").rglob("*.html")}
        self.assertTrue(self.paginas)

    def liberado(self, diretiva: str, url: str) -> bool:
        return any(url.startswith(f) for f in self.csp[diretiva] if f.startswith("https:"))

    def testNinguemEmbuteOSite(self):
        self.assertEqual(self.csp["frame-ancestors"], ["'none'"])

    def testScriptEEstiloDeForaEstaoLiberados(self):
        for pagina, html in self.paginas.items():
            for diretiva, padrao in (
                ("script-src", r'<script[^>]*\bsrc="(https:[^"]+)"'),
                ("style-src", r'<link rel="stylesheet" href="(https:[^"]+)"'),
            ):
                for url in re.findall(padrao, html):
                    self.assertTrue(self.liberado(diretiva, url), f"{pagina.name}: {url}")

    def testMapaEstaLiberado(self):
        for js in (RAIZ / "site").rglob("*.js"):
            for url in re.findall(r"tileLayer\('(https:[^']+)'", js.read_text()):
                self.assertTrue(self.liberado("img-src", url), f"{js.name}: {url}")

    def testNadaEmbutidoNaPagina(self):
        # A CSP não libera script nem estilo dentro do HTML: eles não rodariam.
        embutido = re.compile(r'<script(?![^>]*\bsrc=)|<style|\sstyle="|\son[a-z]+="')
        for pagina, html in self.paginas.items():
            self.assertIsNone(embutido.search(html), pagina.name)


class TestBanco(unittest.TestCase):
    def testComposeNaoEscondeOsScriptsDaImagem(self):
        compose = (RAIZ / "cloud/docker-compose.yml").read_text()
        self.assertNotRegex(compose, r":/docker-entrypoint-initdb\.d(:|\s)")
        for arquivo in (RAIZ / "cloud/timescaledb/init").iterdir():
            self.assertIn(f"/docker-entrypoint-initdb.d/{arquivo.name}:ro", compose)


if __name__ == "__main__":
    unittest.main()
