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

    def testBancoSoFicaProntoQuandoAtendePelaRede(self):
        compose = (RAIZ / "cloud/docker-compose.yml").read_text()
        self.assertRegex(compose, r'"pg_isready -h 127\.0\.0\.1 ')


# `scripts/testar.sh` não copia `.github` para o container: lá isto não existe.
if (RAIZ / ".github").is_dir():

    class TestDependabot(unittest.TestCase):
        def setUp(self) -> None:
            texto = (RAIZ / ".github/dependabot.yml").read_text()
            self.blocos: dict[str, set[str]] = {}
            for bloco in texto.split("- package-ecosystem: ")[1:]:
                nome = bloco.split('"')[1]
                self.blocos.setdefault(nome, set()).update(re.findall(r'"(/[^"]*)"', bloco))

        def testCobreTudoOQueANuvemInstala(self):
            for nome, arquivo in (("pip", "requirements.txt"), ("docker", "Dockerfile")):
                pastas = {f"/{p.parent.relative_to(RAIZ)}" for p in (RAIZ / "cloud").rglob(arquivo)}
                self.assertTrue(pastas)
                self.assertLessEqual(pastas, self.blocos.get(nome, set()), nome)

        def testActionsSoSeHouverWorkflow(self):
            # Sem workflow, o Dependabot falha toda semana por não achar o que ler.
            ha = any((RAIZ / ".github").glob("workflows/*.y*ml"))
            self.assertEqual("github-actions" in self.blocos, ha)


if __name__ == "__main__":
    unittest.main()
