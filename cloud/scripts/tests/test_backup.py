"""O backup sem Docker: um `docker` de mentira faz o papel do contêiner.

    cd cloud/scripts && python -m unittest discover -s tests
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]

DOCKER_FALSO = """#!/bin/sh
echo "$*" >> "$REGISTRO"
case "$*" in
  *extversion*) echo 2.24.0 ;;
  *createdb*) exit "${FALHA_CRIAR:-0}" ;;
  *pg_dump*) printf copia; exit "${FALHA_DUMP:-0}" ;;
  *pg_restore*) cat > /dev/null; exit "${FALHA_LEITURA:-0}" ;;
esac
"""


class TestBackup(unittest.TestCase):
    def setUp(self) -> None:
        temporaria = tempfile.TemporaryDirectory()
        self.addCleanup(temporaria.cleanup)
        base = Path(temporaria.name)
        self.pasta = base / "copias"
        self.pasta.mkdir()
        self.registro = base / "registro"
        self.registro.touch()
        docker = base / "docker"
        docker.write_text(DOCKER_FALSO)
        docker.chmod(0o755)
        self.ambiente = os.environ | {
            "PATH": f"{base}:{os.environ['PATH']}",
            "REGISTRO": str(self.registro),
        }

    def rodar(self, script: str, *args: str, **ambiente: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(SCRIPTS / script), *args],
            env=self.ambiente | ambiente, capture_output=True, text=True, timeout=30,
        )

    def antigas(self, quantas: int) -> list[str]:
        nomes = [f"robo-202601{dia:02d}-030000-ts2.24.0.dump" for dia in range(1, quantas + 1)]
        for nome in nomes:
            (self.pasta / nome).write_text("antiga")
        return nomes

    def naPasta(self) -> list[str]:
        return sorted(p.name for p in self.pasta.iterdir())

    def testGuardaSoAsMaisNovas(self):
        nomes = self.antigas(5)
        (self.pasta / "anotacao.txt").write_text("não é cópia")
        feito = self.rodar("backup-banco.sh", str(self.pasta), GUARDAR="3")
        self.assertEqual(feito.returncode, 0, feito.stderr)
        anotacao, *copias = self.naPasta()
        self.assertEqual(anotacao, "anotacao.txt")
        self.assertEqual(copias[:2], nomes[-2:])
        self.assertEqual(len(copias), 3)
        nova = self.pasta / copias[-1]
        self.assertTrue(nova.name.endswith("-ts2.24.0.dump"))
        self.assertEqual(nova.read_text(), "copia")
        self.assertEqual(nova.stat().st_mode & 0o077, 0, "só o dono lê a telemetria")

    def testCopiaRuimNaoApagaAsBoas(self):
        nomes = self.antigas(3)
        for falha in ("FALHA_DUMP", "FALHA_LEITURA"):
            with self.subTest(falha):
                feito = self.rodar("backup-banco.sh", str(self.pasta), GUARDAR="1", **{falha: "1"})
                self.assertNotEqual(feito.returncode, 0)
                self.assertEqual(self.naPasta(), nomes)

    def testNuncaGuardaZero(self):
        nomes = self.antigas(2)
        for valor in ("0", "-1", "tudo"):
            self.assertNotEqual(
                self.rodar("backup-banco.sh", str(self.pasta), GUARDAR=valor).returncode, 0
            )
        self.assertEqual(self.naPasta(), nomes)

    def testRestauracaoQueFalhaApagaSoOBancoQueCriou(self):
        [nome] = self.antigas(1)
        feito = self.rodar(
            "restaurar-banco.sh", str(self.pasta / nome), "ensaio", FALHA_LEITURA="1"
        )
        self.assertNotEqual(feito.returncode, 0)
        ultimo = self.registro.read_text().splitlines()[-1]
        self.assertTrue(ultimo.endswith("dropdb --force ensaio"), ultimo)

    def testRestaurarNaoApagaBancoQueJaExistia(self):
        [nome] = self.antigas(1)
        feito = self.rodar("restaurar-banco.sh", str(self.pasta / nome), FALHA_CRIAR="1")
        self.assertNotEqual(feito.returncode, 0)
        self.assertNotIn("dropdb", self.registro.read_text())

    def testRestaurarSoAceitaNomeDeBancoSimples(self):
        [nome] = self.antigas(1)
        feito = self.rodar("restaurar-banco.sh", str(self.pasta / nome), 'robo"; DROP')
        self.assertNotEqual(feito.returncode, 0)
        self.assertEqual(self.registro.read_text(), "", "nem chegou ao banco")


if __name__ == "__main__":
    unittest.main()
