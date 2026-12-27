"""Publica um turno de conversa com o código do RobotEye, no Python da ponte.

    provar_conversa.py <texto secreto>

O texto entra como se tivesse sido ouvido e respondido; quem confere que ele não
chegou à nuvem é o provar_nuvem.py.
"""

import sys
import time

from roboteye.core.events import (
    AssistantReply,
    EventBus,
    SpeechFinished,
    SpeechHeard,
    SpeechStarted,
    ThinkingStarted,
    UserMessage,
)
from roboteye.core.telemetriaConversa import PublicadorMqtt, TelemetriaConversa

segredo = sys.argv[1]
publicador = PublicadorMqtt()
fim = time.time() + 10
while not publicador.cliente.is_connected():
    if time.time() > fim:
        raise SystemExit("o RobotEye não conectou no broker do Pi")
    time.sleep(0.05)
bus = EventBus()
TelemetriaConversa(publicador, modeloIa="homologacao", modeloEscuta="homologacao").ligar(bus)
for evento in (
    SpeechHeard(raw=segredo, accepted=segredo, ms=120.0),
    UserMessage(segredo),
    ThinkingStarted(),
    AssistantReply(segredo),
    SpeechStarted(segredo),
    SpeechFinished(),
):
    bus.publish(evento)
time.sleep(1)  # QoS 0: dá tempo de a mensagem sair antes de fechar
publicador.fechar()
