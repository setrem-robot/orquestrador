"""O systemd da homologação: roda as unidades de pi/systemd como elas mandam.

    servicos.py broker     sobe o mosquitto do apt e confere a porta
    servicos.py iniciar    deixa os serviços do corpo rodando em segundo plano

Lê ExecStart, User e Environment do próprio .service, e religa quem cai depois
de RestartSec, igual ao systemd. As trocas em relação ao robô estão em TROCAS.
"""

import os
import pwd
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

UNIDADES = Path("/home/setrem/setrem-robot/pi/systemd")
LOGS = Path("/var/log/homologacao")
TROCAS = {
    "robo-orquestrador": {},
    # DEBUG é o que faz o acionamento simulado anotar cada velocidade aplicada.
    "robo-motores": {"MOTORES_BACKEND": "simulado", "LOG_LEVEL": "DEBUG"},
    "robo-telemetria": {"TELEMETRIA_INTERVALO_S": "2"},
    # Sem nmcli e sem serial: provam que sobem e aguentam a falta, e só isso.
    "robo-wifi": {},
    "robo-gps": {},
}


def portaAberta() -> bool:
    try:
        socket.create_connection(("127.0.0.1", 1883), timeout=1).close()
        return True
    except OSError:
        return False


def subirBroker() -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    os.makedirs("/run/mosquitto", exist_ok=True)
    subprocess.run(["chown", "mosquitto:", "/run/mosquitto"], check=True)
    with open(LOGS / "mosquitto.log", "ab") as log:
        processo = subprocess.Popen(
            ["mosquitto", "-v", "-c", "/etc/mosquitto/mosquitto.conf"],
            stdout=log, stderr=log, start_new_session=True,
        )
    for _ in range(100):
        if portaAberta():
            return
        if processo.poll() is not None:
            break
        time.sleep(0.1)
    raise SystemExit("o mosquitto do Pi não subiu:\n" + (LOGS / "mosquitto.log").read_text()[-1500:])


def lerUnidade(nome: str) -> dict:
    lido = {"env": {}, "User": "root", "RestartSec": "1", "Restart": "no"}
    for linha in (UNIDADES / f"{nome}.service").read_text().splitlines():
        chave, igual, valor = linha.strip().partition("=")
        if not igual or chave.startswith("#"):
            continue
        if chave == "Environment":
            nomeVar, _, conteudo = valor.strip('"').partition("=")
            lido["env"][nomeVar] = conteudo
        else:
            lido[chave] = valor
    return lido


def manter(nome: str) -> None:
    unidade = lerUnidade(nome)
    env = {"PATH": os.environ["PATH"], **unidade["env"], **TROCAS[nome]}
    dono = pwd.getpwnam(unidade["User"])
    while True:
        with open(LOGS / f"{nome}.log", "ab") as log:
            codigo = subprocess.run(
                unidade["ExecStart"].split(), env=env, cwd=unidade.get("WorkingDirectory"),
                stdout=log, stderr=log, user=dono.pw_uid, group=dono.pw_gid, extra_groups=[],
            ).returncode
        with open(LOGS / f"{nome}.quedas", "a") as quedas:
            quedas.write(f"{time.time()} codigo={codigo}\n")
        if unidade["Restart"] != "always":
            return
        time.sleep(float(unidade["RestartSec"]))


if __name__ == "__main__":
    if sys.argv[1] == "broker":
        subirBroker()
    else:
        LOGS.mkdir(parents=True, exist_ok=True)
        for nome in TROCAS:
            threading.Thread(target=manter, args=(nome,)).start()
