"""Quanto o banco e a API levaram para ficar saudáveis, contra o limite da nuvem.

A homologação espera mais que a VM (compose.yml). Isto mostra o que essa folga
esconderia. Só avisa: aqui o disco é dividido com outros trabalhos.
"""

import json
import os
import re
import subprocess
from datetime import datetime

COMPOSE = os.environ["HOMOLOG_COMPOSE"].split()


def rodar(*comando: str):
    return json.loads(subprocess.run(comando, capture_output=True, check=True, timeout=60).stdout)


def segundos(duracao: str) -> float:
    """"1m30s" -> 90."""
    return sum(float(n) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[u]
               for n, u in re.findall(r"([\d.]+)(ms|h|m|s)", duracao))


def instante(texto: str) -> datetime:
    return datetime.fromisoformat(texto)


def mostrar(nome: str, levou: float, limite: float) -> None:
    aviso = "[AVISO ]" if levou > limite else "[  OK  ]"
    print(f"    {aviso} {nome}: {levou:.1f} s (na nuvem o limite é {limite:.0f} s)")


def estado(servico: str) -> dict:
    ident = subprocess.run([*COMPOSE, "ps", "-q", servico], capture_output=True, text=True, check=True).stdout.strip()
    return rodar("docker", "inspect", ident)[0]["State"]


def main() -> None:
    # Só o arquivo da nuvem, sem o nosso por cima: o primeiro -f.
    nuvem = rodar(*COMPOSE[: COMPOSE.index("-f") + 2], "config", "--format", "json")["services"]
    banco, api = (nuvem[s]["healthcheck"] for s in ("timescaledb", "api"))
    # O compose só inicia a API quando o banco fica saudável.
    subiu = instante(estado("api")["StartedAt"]) - instante(estado("timescaledb")["StartedAt"])
    mostrar("primeira subida do banco", subiu.total_seconds(),
            segundos(banco["start_period"]) + segundos(banco["interval"]) * banco["retries"])
    voltas = [(instante(v["End"]) - instante(v["Start"])).total_seconds() for v in estado("api")["Health"]["Log"]]
    mostrar("resposta mais lenta da API ao healthcheck", max(voltas), segundos(api["timeout"]))


if __name__ == "__main__":
    main()
