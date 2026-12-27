"""Prova o caminho do comando, dentro do contêiner do Pi, no Python da ponte.

    bytes do BLE -> PonteBLE -> EntregaMqtt -> mosquitto -> orquestrador
                 -> motores (rampa, vigia) -> AcionamentoSimulado

Só o rádio é de mentira: os bytes entram em `PonteBLE.aoReceber`, a função que o
bluezero chama. O que conta como "o robô andou" é a velocidade APLICADA pelo
acionamento (linhas `simulado:` do log do serviço), e não o status anunciado,
que só diz o alvo.
"""

import datetime
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt
from resultado import Resultado
from roboteye.ble import EntregaMqtt, PonteBLE
from servicos import LOGS, TROCAS, subirBroker

REPETICAO_S = 0.3  # o app repete o comando a cada 300 ms com o dedo no botão
PARADA_MAX_S = 0.3
SILENCIO_S = (0.8, 1.6)  # vigia de 1 s, volta de 50 ms e folga da máquina
CORPO, PONTE = "corpo", "corpo+RobotEye"

r = Resultado()


class Motor:
    """Acompanha o log do serviço: [(instante, esquerda, direita), ...]."""

    LINHA = re.compile(r"^(\S+ \S+),(\d+) .*simulado: esquerda=(-?[\d.]+) direita=(-?[\d.]+)")

    def __init__(self) -> None:
        self.aplicadas: list[tuple[float, float, float]] = []
        self.arquivo = open(LOGS / "robo-motores.log", errors="replace")
        threading.Thread(target=self.acompanhar, daemon=True).start()

    def acompanhar(self) -> None:
        resto = ""
        while True:
            resto += self.arquivo.read()
            *linhas, resto = resto.split("\n")
            for linha in linhas:
                if m := self.LINHA.match(linha):
                    quando = datetime.datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").timestamp()
                    self.aplicadas.append((quando + int(m[2]) / 1000, float(m[3]), float(m[4])))
            time.sleep(0.01)

    @property
    def andando(self) -> bool:
        return bool(self.aplicadas) and any(self.aplicadas[-1][1:])

    def movimentosDesde(self, instante: float) -> list:
        return [a for a in self.aplicadas if a[0] > instante and any(a[1:])]


def esperar(condicao, limite: float) -> float | None:
    inicio = time.time()
    while time.time() - inicio < limite:
        if condicao():
            return time.time() - inicio
        time.sleep(0.01)
    return None


def escrever(ponte: PonteBLE, comando: dict) -> None:
    ponte.aoReceber(list((json.dumps(comando, separators=(",", ":")) + "\n").encode()))


def segurar(ponte: PonteBLE, comando: dict, duracao: float) -> None:
    """O dedo no botão: o mesmo comando a cada 300 ms."""
    fim = time.time() + duracao
    while time.time() < fim:
        escrever(ponte, comando)
        time.sleep(REPETICAO_S)


def quieto(motor: Motor, desde: float, duracao: float) -> bool:
    time.sleep(duracao)
    return not motor.andando and not motor.movimentosDesde(desde)


def quedas(unidade: str) -> int:
    arquivo = LOGS / f"{unidade}.quedas"
    return len(arquivo.read_text().splitlines()) if arquivo.exists() else 0


def conferirQuedas() -> None:
    """Depois das provas: quem caiu no meio e voltou passaria despercebido."""
    for unidade in TROCAS:
        caiu = quedas(unidade)
        r.anotar(CORPO, not caiu, f"{unidade} não caiu durante as provas", f"{caiu} quedas" if caiu else "")


def conferirServicos() -> bool:
    """Vivo é ter batimento NOVO com `ts`, e não o 'online' retido de antes."""
    vivos: dict[str, float] = {}

    def aoReceber(cliente, dados, mensagem) -> None:
        corpo = json.loads(mensagem.payload)
        if corpo.get("status") == "online" and time.time() - corpo.get("ts", 0) < 15:
            vivos[corpo["servico"]] = corpo["ts"]

    ouvinte = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    ouvinte.on_message = aoReceber
    ouvinte.connect("127.0.0.1")
    ouvinte.subscribe("robo/sistema/heartbeat/#")
    ouvinte.loop_start()
    # O gps só dá sinal de vida depois de abrir a serial, que aqui não existe.
    nomes = {u: u.removeprefix("robo-") for u in TROCAS if u != "robo-gps"}
    esperar(lambda: set(nomes.values()) <= set(vivos), 30)
    ouvinte.loop_stop()
    for unidade, nome in nomes.items():
        caiu = quedas(unidade)
        detalhe = ""
        if nome not in vivos or caiu:
            linhas = (LOGS / f"{unidade}.log").read_text().strip().splitlines()
            detalhe = f"{caiu} quedas; última linha: {linhas[-1] if linhas else 'sem log'}"
        r.anotar(CORPO, nome in vivos and not caiu, f"serviço {nome} no ar", detalhe)
    log = LOGS / "robo-gps.log"
    procura = esperar(lambda: log.exists() and "Não consegui abrir" in log.read_text(errors="replace"), 10)
    r.anotar(CORPO, procura is not None and not quedas("robo-gps"), "serviço gps sobe e insiste sem a serial")
    return {"orquestrador", "motores"} <= set(vivos)


def provarMovimento(ponte: PonteBLE, motor: Motor) -> None:
    escrever(ponte, {"cmd": "F"})
    demora = esperar(lambda: motor.andando, 3)
    if not r.anotar(PONTE, demora is not None, "linha JSON do BLE chega ao motor simulado",
                    f"{demora * 1000:.0f} ms" if demora is not None else "motor não andou em 3 s"):
        return
    segurar(ponte, {"cmd": "F"}, 1.5)
    ultima = motor.aplicadas[-1][1:]
    r.anotar(CORPO, ultima == (0.6, 0.6), "frente segura chega à velocidade pedida", f"aplicado {ultima}")

    pediu = time.time()
    escrever(ponte, {"cmd": "S"})
    demora = esperar(lambda: not motor.andando, 3)
    r.anotar(CORPO, demora is not None and demora <= PARADA_MAX_S, "STOP para o motor",
             f"{demora * 1000:.0f} ms, teto {PARADA_MAX_S * 1000:.0f}" if demora is not None else "não parou em 3 s")
    r.anotar(CORPO, quieto(motor, pediu + PARADA_MAX_S, 3), "depois do STOP nada volta a andar em 3 s")

    # A corrida do STOP: rajadas de movimento com a parada colada atrás.
    # Metade com o motor já andando; na outra a parada vai junto com a rajada, e
    # aí ele pode nem chegar a sair do lugar.
    voltou = andou = 0
    for i in range(40):
        inicio = time.time()
        for _ in range(3):
            escrever(ponte, {"cmd": "FBLR"[i // 2 % 4]})
        if i % 2:
            esperar(lambda: motor.movimentosDesde(inicio), 1)
            time.sleep(0.02 * (i % 7))
            andou += bool(motor.movimentosDesde(inicio)) and motor.andando
        pediu = time.time()
        escrever(ponte, {"cmd": "S"})
        esperar(lambda: not motor.andando, 1)
        voltou += not quieto(motor, pediu + PARADA_MAX_S, 0.5)
    r.anotar(CORPO, voltou == 0 and andou == 20, "STOP colado em rajada de movimento",
             f"{voltou} de 40 voltaram a andar; andava antes do STOP em {andou} de 20")


def provarSilencio(ponte: PonteBLE, motor: Motor) -> None:
    pediu = time.time()
    escrever(ponte, {"cmd": "F"})
    andou = esperar(lambda: motor.andando, 2) is not None
    parou = andou and esperar(lambda: not motor.andando, 4) is not None
    levou = time.time() - pediu
    r.anotar(CORPO, parou and SILENCIO_S[0] <= levou <= SILENCIO_S[1], "silêncio de 1 s para o motor",
             f"parou em {levou:.2f} s" if parou else "não parou" if andou else "nem andou")


def provarDesconexao(ponte: PonteBLE, motor: Motor) -> None:
    ponte.aoConectar()
    segurar(ponte, {"cmd": "F"}, 0.6)
    andava, caiu = motor.andando, time.time()
    ponte.aoDesconectar()
    demora = esperar(lambda: not motor.andando, 3)
    passou = andava and demora is not None and demora <= PARADA_MAX_S
    r.anotar(PONTE, passou and quieto(motor, caiu + PARADA_MAX_S, 2), "desconexão do celular para o motor",
             f"{demora * 1000:.0f} ms" if andava and demora is not None else "não andava ou não parou")


def provarQuedaDoBroker(ponte: PonteBLE, motor: Motor) -> None:
    segurar(ponte, {"cmd": "F"}, 0.6)
    andava, caiu = motor.andando, time.time()
    subprocess.run(["pkill", "-9", "-x", "mosquitto"], check=True)
    segurar(ponte, {"cmd": "F"}, 2)  # o dedo continua no botão, sem broker
    escrever(ponte, {"cmd": "S"})
    r.anotar(CORPO, andava and quieto(motor, caiu + SILENCIO_S[1], 1), "queda do broker para o motor")

    subirBroker()
    voltou = time.time()
    # 35 s: a espera de reconexão do paho nos serviços chega a 30 s.
    limpo = quieto(motor, voltou, 35)
    r.anotar(PONTE, limpo, "broker que volta não reproduz movimento velho",
             "" if limpo else f"motor andou {len(motor.movimentosDesde(voltou))} vezes sem ninguém no botão")
    escrever(ponte, {"cmd": "F"})
    r.anotar(PONTE, esperar(lambda: motor.andando, 3) is not None, "comando novo funciona depois da volta")
    escrever(ponte, {"cmd": "S"})


def main() -> None:
    if not conferirServicos():
        r.anotar(CORPO, False, "provas de movimento", "não executadas: roteador ou motores fora do ar")
        r.sair()
    motor = Motor()
    entrega = EntregaMqtt()
    entrega.conectar()
    esperar(entrega.cliente.is_connected, 10)
    ponte = PonteBLE(entrega)
    for prova in (provarMovimento, provarSilencio, provarDesconexao, provarQuedaDoBroker):
        try:
            prova(ponte, motor)
            escrever(ponte, {"cmd": "S"})
            time.sleep(0.5)
        except Exception as exc:
            r.anotar(CORPO, False, prova.__name__, f"erro na prova: {exc!r}")
    conferirQuedas()
    r.sair()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
