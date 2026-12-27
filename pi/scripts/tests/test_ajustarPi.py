"""ajustar-pi.sh com arquivos de boot e `systemctl` de mentira."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "ajustar-pi.sh"

# Cada unit é um arquivo em $UNITS com "enabled" ou "disabled" dentro.
SYSTEMCTL = """#!/bin/bash
acao="$1"; unit="${@: -1}"
case "$acao" in
    show) echo "$DEPENDEM"; echo; echo "shutdown.target" ;;
    is-enabled) cat "$UNITS/$unit" 2>/dev/null || { echo not-found; exit 4; } ;;
    enable|disable)
        echo "$*" >> "$REGISTRO"
        [ "${FALHA:-}" != 1 ] && [ "${FALHA:-}" != "$unit" ] || exit 1
        echo "${acao}d" > "$UNITS/$unit" ;;
esac
"""
# Anota o que há na pasta de boot na hora de gravar no cartão.
SYNC = """#!/bin/bash
echo "sync" $(ls "$BOOT_DIR" | grep -v antes-ajuste) >> "$REGISTRO"
"""
CMDLINE = "console=tty1 root=PARTUUID=ab-02 rootfstype=ext4 rootwait quiet\n"
CONFIG = "arm_64bit=1\n[pi4]\narm_boost=1\n"
CARGA = "dtparam=rtc_bbat_vchg=3000000"
BATERIA = "--bateria-recarregavel-ml2020"
ESPERA = "NetworkManager-wait-online.service"


class TestAjustarPi(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.boot, self.units, falsos = (self.raiz / n for n in ("boot", "units", "bin"))
        for nova in (self.boot, self.units, falsos):
            nova.mkdir()
        for nome, texto in (
            ("systemctl", SYSTEMCTL),
            ("id", '#!/bin/bash\necho "${UID_FALSO:-0}"\n'),
            ("sync", SYNC),
        ):
            (falsos / nome).write_text(texto)
            (falsos / nome).chmod(0o755)
        self.cmdline = self.boot / "cmdline.txt"
        self.config = self.boot / "config.txt"
        self.cmdline.write_text(CMDLINE)
        self.config.write_text(CONFIG)
        for unit in ("pi-temp-log.service", ESPERA):
            (self.units / unit).write_text("enabled\n")
        self.registro = self.raiz / "registro"
        self.registro.touch()
        self.ambiente = {
            **os.environ,
            "PATH": f"{falsos}:{os.environ['PATH']}",
            "BOOT_DIR": str(self.boot),
            "ESTADO_DIR": str(self.raiz / "estado"),
            "RC_LOCAL": str(self.raiz / "rc.local"),
            "UNITS": str(self.units),
            "REGISTRO": str(self.registro),
            "DEPENDEM": "mosquitto.service ollama.service roboteye-update.service",
        }

    def rodar(self, *args: str, codigo: int = 0, **ambiente: str) -> str:
        saida = subprocess.run(
            ["bash", str(SCRIPT), *args], env={**self.ambiente, **ambiente},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(saida.returncode, codigo, saida.stdout + saida.stderr)
        return saida.stdout + saida.stderr

    def retrato(self) -> dict[str, str]:
        return {
            str(a.relative_to(self.raiz)): a.read_text()
            for a in sorted(self.raiz.rglob("*")) if a.is_file()
        }

    def testMostrarNaoMudaNadaENaoPedeRoot(self):
        antes = self.retrato()
        saida = self.rodar("--mostrar", BATERIA, UID_FALSO="1000")
        self.assertEqual(saida.count("[mudaria]"), 4, saida)
        self.assertEqual(self.retrato(), antes)

    def testSemSudoNaoMudaNada(self):
        antes = self.retrato()
        self.rodar(codigo=1, UID_FALSO="1000")
        self.assertEqual(self.retrato(), antes)

    def testAplica(self):
        self.rodar()
        self.assertEqual((self.units / "pi-temp-log.service").read_text(), "disabled\n")
        self.assertEqual((self.units / ESPERA).read_text(), "disabled\n")
        self.assertEqual(self.cmdline.read_text(), CMDLINE.strip() + " cgroup_enable=memory\n")
        copias = list(self.boot.glob("cmdline.txt.antes-ajuste-*"))
        self.assertEqual([c.read_text() for c in copias], [CMDLINE])

    def testBateriaSoComOpcaoExplicita(self):
        saida = self.rodar()
        self.assertIn("perigoso", saida)
        self.assertEqual(self.config.read_text(), CONFIG)
        self.rodar(BATERIA)
        self.assertEqual(self.config.read_text(), f"{CONFIG}\n[all]\n{CARGA}\n")
        self.assertEqual(len(list(self.boot.glob("config.txt.antes-ajuste-*"))), 1)

    def testRodarDeNovoNaoMudaNada(self):
        self.rodar(BATERIA)
        antes = self.retrato()
        self.assertNotIn("[mudando]", self.rodar(BATERIA))
        self.assertEqual(self.retrato(), antes)

    def testDesfazer(self):
        self.rodar(BATERIA)
        # Mudança de outra pessoa depois do ajuste: a volta não pode apagá-la.
        self.config.write_text(self.config.read_text() + "dtparam=spi=on\n")
        self.cmdline.write_text(self.cmdline.read_text().strip() + " fbcon=map:0\n")
        self.rodar("--desfazer")
        self.assertEqual((self.units / "pi-temp-log.service").read_text(), "enabled\n")
        self.assertEqual((self.units / ESPERA).read_text(), "enabled\n")
        self.assertEqual(self.cmdline.read_text(), CMDLINE.strip() + " fbcon=map:0\n")
        self.assertNotIn("rtc_bbat_vchg", self.config.read_text())
        self.assertIn("dtparam=spi=on", self.config.read_text())
        self.assertIn("nada a desfazer", self.rodar("--desfazer"))

    def testDesfazerNaoLigaOQueJaEstavaDesligado(self):
        (self.units / ESPERA).write_text("disabled\n")
        self.rodar()
        self.rodar("--desfazer")
        self.assertEqual((self.units / ESPERA).read_text(), "disabled\n")

    def testServicoDesconhecidoEsperandoARedeMantemAEspera(self):
        saida = self.rodar(DEPENDEM="mosquitto.service montar-nas.service")
        self.assertIn("montar-nas.service", saida)
        self.assertEqual((self.units / ESPERA).read_text(), "enabled\n")

    def testComoOPiEstavaEm26DeDezembro(self):
        # rc-local.service é a de fábrica do Debian: sem /etc/rc.local, não roda.
        dependem = ("mosquitto.service ollama.service rc-local.service "
                    "robo-telemetria.service roboteye-update.service")
        self.cmdline.write_text(CMDLINE.strip())  # sem quebra de linha no fim
        self.rodar(DEPENDEM=dependem)
        self.assertEqual((self.units / ESPERA).read_text(), "disabled\n")
        self.assertEqual(self.cmdline.read_text(), CMDLINE.strip() + " cgroup_enable=memory")

    def testRcLocalSoSeguraAEsperaSeForExecutavel(self):
        rcLocal = self.raiz / "rc.local"
        rcLocal.write_text("#!/bin/sh\n")
        rcLocal.chmod(0o755)
        self.assertIn("rc-local.service", self.rodar(DEPENDEM="rc-local.service"))
        self.assertEqual((self.units / ESPERA).read_text(), "enabled\n")
        rcLocal.chmod(0o644)
        self.rodar(DEPENDEM="rc-local.service")
        self.assertEqual((self.units / ESPERA).read_text(), "disabled\n")

    def testArquivoDeBootEstranhoNaoETocado(self):
        for texto in ("", "root=a\nroot=b\n", "quiet\n", f"cgroup_disable=memory {CMDLINE}"):
            with self.subTest(texto=texto):
                self.cmdline.write_text(texto)
                self.rodar()
                self.assertEqual(self.cmdline.read_text(), texto)

    def testOutraCargaDefinidaNaoETrocada(self):
        texto = CONFIG + "dtparam=rtc_bbat_vchg=2500000\n"
        self.config.write_text(texto)
        self.rodar(BATERIA)
        self.assertEqual(self.config.read_text(), texto)

    def testFalhaNoMeioParaEAindaDaParaDesfazer(self):
        self.rodar(codigo=1, FALHA="1")
        self.assertEqual(self.cmdline.read_text(), CMDLINE)
        self.assertIn("pi-temp-log", (self.raiz / "estado" / "feito").read_text())

    def testTemPermissaoDeExecucao(self):
        # No git, e não só no disco: é do git que o Pi recebe o arquivo.
        modo = ""
        if shutil.which("git"):
            modo = subprocess.run(
                ["git", "ls-files", "-s", SCRIPT.name], cwd=SCRIPT.parent,
                capture_output=True, text=True, check=False,
            ).stdout
        self.assertTrue(modo.startswith("100755") if modo else os.access(SCRIPT, os.X_OK), modo)

    def testDesfazerSegueDepoisDeUmaFalhaEDaParaTentarDeNovo(self):
        self.rodar(BATERIA)
        saida = self.rodar("--desfazer", codigo=1, FALHA="pi-temp-log.service")
        # O resto voltou, e o aviso diz o que ficou.
        self.assertEqual(self.cmdline.read_text(), CMDLINE)
        self.assertNotIn("rtc_bbat_vchg", self.config.read_text())
        self.assertEqual((self.units / ESPERA).read_text(), "enabled\n")
        self.assertIn("NÃO voltou: unit pi-temp-log.service", saida)
        self.assertEqual(
            (self.raiz / "estado" / "feito").read_text(), "unit pi-temp-log.service --now\n")
        self.rodar("--desfazer")
        self.assertEqual((self.units / "pi-temp-log.service").read_text(), "enabled\n")
        self.assertIn("nada a desfazer", self.rodar("--desfazer"))

    def testDesfazerComecaPelosArquivosDeBoot(self):
        self.rodar(BATERIA)
        self.registro.write_text("")
        (self.raiz / "bin" / "systemctl").write_text(
            f'#!/bin/bash\ncat "{self.cmdline}" "{self.config}" >> "$REGISTRO"\n')
        self.rodar("--desfazer")
        self.assertNotIn("cgroup_enable", self.registro.read_text())
        self.assertNotIn("rtc_bbat_vchg", self.registro.read_text())

    def testVoltaGravaAoLadoAntesDeTrocar(self):
        self.rodar(BATERIA)
        self.registro.write_text("")
        self.rodar("--desfazer")
        passos = [l for l in self.registro.read_text().splitlines() if l.startswith("sync")]
        inteiro = "sync cmdline.txt config.txt"
        self.assertEqual(passos[:4], [
            "sync cmdline.txt config.txt config.txt.novo", inteiro,
            "sync cmdline.txt cmdline.txt.novo config.txt", inteiro,
        ])

    def testArquivoDeBootSumidoNaVoltaNaoViraArquivoVazio(self):
        self.rodar()
        self.cmdline.unlink()
        self.assertIn("NÃO voltou: cmdline", self.rodar("--desfazer", codigo=1))
        self.assertFalse(self.cmdline.exists())

    def testIdaEVoltaDeixaOsArquivosIguaisByteAByte(self):
        for cmdline, config in (
            (CMDLINE, CONFIG),
            (CMDLINE.strip(), CONFIG.strip()),
            (CMDLINE.strip() + " \r\n", CONFIG.replace("\n", "\r\n")),
            (CMDLINE + "\n", CONFIG + "\n\n[all]\n"),
        ):
            with self.subTest(cmdline=cmdline, config=config):
                self.cmdline.write_bytes(cmdline.encode())
                self.config.write_bytes(config.encode())
                for _ in range(2):
                    self.rodar(BATERIA)
                    self.assertIn(CARGA, self.config.read_text().splitlines())
                    self.assertIn("cgroup_enable=memory", self.cmdline.read_text().split())
                    self.assertNotIn("[mudando]", self.rodar(BATERIA))
                    self.rodar("--desfazer")
                self.assertEqual(self.cmdline.read_bytes(), cmdline.encode())
                self.assertEqual(self.config.read_bytes(), config.encode())

    def testVoltaMantemOAllDeQuemEscreveuDepois(self):
        # Sem o [all], a linha nova cairia no filtro [pi4] de cima.
        self.rodar(BATERIA)
        self.config.write_text(self.config.read_text() + "dtparam=spi=on\n")
        self.rodar("--desfazer")
        self.assertEqual(self.config.read_text(), f"{CONFIG}\n[all]\ndtparam=spi=on\n")

    def testVoltaAvisaSeACargaFoiMudadaPorOutro(self):
        self.rodar(BATERIA)
        self.config.write_text(self.config.read_text().replace("3000000", "2500000"))
        self.assertIn("NÃO voltou: bateria", self.rodar("--desfazer", codigo=1))


if __name__ == "__main__":
    unittest.main()
