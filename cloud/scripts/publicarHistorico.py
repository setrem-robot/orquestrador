"""Publica no MQTT horas de telemetria falsa **do passado**, como se o robô tivesse rodado.

O `roboFalso.py` publica o agora; o `semearDemonstracao.py` grava no banco e
precisa rodar ao lado dele. Este fica no meio: roda de qualquer máquina que
alcance o broker, e cada mensagem leva no `ts` o instante em que "aconteceu"
— o ingestor grava por ele, não pela hora de chegada. Tudo vai marcado com
`"demo": true`; `semearDemonstracao.py --limpar` apaga.

Uso (ontem, das 19h à meia-noite):
    python cloud/scripts/publicarHistorico.py --host 100.118.95.115 \\
        --fim 2026-12-04T23:59-03:00 --horas 5
    python cloud/scripts/publicarHistorico.py --contar ...   só conta, não publica

Usuário e senha do broker vêm de MQTT_USERNAME / MQTT_PASSWORD (ou --env com o
caminho de um .env). Requer `paho-mqtt`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from collections import Counter
from datetime import datetime

import telemetriaFalsa as falsa


def lerEnv(caminho: str) -> dict[str, str]:
    with open(caminho, encoding="utf-8") as arquivo:
        return dict(
            linha.strip().split("=", 1)
            for linha in arquivo
            if "=" in linha and not linha.lstrip().startswith("#")
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default=os.environ.get("MQTT_HOST", "127.0.0.1"))
    parser.add_argument("--porta", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    parser.add_argument("--env", help=".env com MQTT_USERNAME e MQTT_PASSWORD")
    parser.add_argument("--horas", type=float, default=5.0)
    parser.add_argument("--fim", type=datetime.fromisoformat, required=True,
                        help="fim da janela, ISO 8601 com fuso (ex.: 2026-12-04T23:59-03:00)")
    parser.add_argument("--contar", action="store_true", help="só conta o que publicaria")
    argumentos = parser.parse_args()
    if argumentos.fim.tzinfo is None:
        parser.error("--fim precisa de fuso, ex.: 2026-12-04T23:59-03:00")

    registros = sorted(falsa.historico(argumentos.horas, argumentos.fim), key=lambda r: r[0])
    print(f"{len(registros)} mensagens de {registros[0][0]:%d/%m %H:%M} a "
          f"{registros[-1][0]:%d/%m %H:%M} (fuso {registros[0][0]:%z}): {dict(Counter(r[1] for r in registros))}")
    if argumentos.contar:
        return 0

    import paho.mqtt.client as mqtt

    env = lerEnv(argumentos.env) if argumentos.env else os.environ
    cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="publicar-historico")
    if env.get("MQTT_USERNAME"):
        cliente.username_pw_set(env["MQTT_USERNAME"], env.get("MQTT_PASSWORD", ""))
    conectado = threading.Event()
    motivo: list[str] = []

    def aoConectar(c, dados, flags, codigo, propriedades=None) -> None:
        motivo.append(str(codigo))
        conectado.set()

    cliente.on_connect = aoConectar
    cliente.connect(argumentos.host, argumentos.porta, keepalive=30)
    cliente.loop_start()
    if not conectado.wait(10) or motivo[0] != "Success":
        print(f"o broker recusou: {motivo[0] if motivo else 'sem resposta'}", file=sys.stderr)
        return 1

    # QoS 1 e esperando a confirmação de cada uma: sem isso o cliente enfileira
    # milhares em memória e fecha antes de o broker receber a metade.
    # Sem `retain`: o estado retido continua sendo o do robô de verdade.
    for i, (_, _, topico, payload) in enumerate(registros, 1):
        info = cliente.publish(topico, json.dumps(payload), qos=1)
        info.wait_for_publish(timeout=10)
        if not info.is_published():
            print(f"o broker parou de confirmar na mensagem {i}; senha ou rede?", file=sys.stderr)
            return 1
        if i % 1000 == 0:
            print(f"  {i}/{len(registros)}")
    cliente.loop_stop()
    cliente.disconnect()
    print("pronto. Para apagar depois: semearDemonstracao.py --limpar (no host do banco)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
