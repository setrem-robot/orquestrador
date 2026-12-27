"""Registro das provas: uma linha por prova, na tela e no log da rodada."""

import os
import sys


class Resultado:
    def __init__(self) -> None:
        self.falhas = 0

    def anotar(self, area: str, passou: bool, prova: str, detalhe: str = "") -> bool:
        self.falhas += not passou
        estado = "  OK  " if passou else "FALHOU"
        print(f"    [{estado}] {area}: {prova}" + (f" ({detalhe})" if detalhe else ""), flush=True)
        return passou

    def sair(self) -> None:
        # `os._exit` porque há threads lendo log e MQTT que não terminam sozinhas.
        sys.stdout.flush()
        os._exit(1 if self.falhas else 0)
