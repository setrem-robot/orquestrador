"""wifi — aplica a configuração de Wi-Fi recebida pelo barramento de comandos.

A credencial chega como qualquer outro comando — app -> Bluetooth -> Pi ->
robo/comando/entrada -> o orquestrador roteia {"tipo":"wifi"} para
robo/wifi/comando. Este serviço assina esse tópico, aplica com o nmcli e
publica o estado da conexão em robo/sistema/wifi (que o orquestrador espelha
para a nuvem).

Como precisa mexer no NetworkManager, roda como root (ver robo-wifi.service).

Configuração por variáveis de ambiente (com defaults sensatos):
    WIFI_IFACE            (default wlan0)
    MQTT_HOST             (default 127.0.0.1)
    MQTT_PORT             (default 1883)
    HEARTBEAT_INTERVALO_S (default 10)
    LOG_LEVEL             (default INFO)
"""

from __future__ import annotations

import logging
import os
import queue
import signal
import time
from typing import Any

from roboCommon import topics
from roboCommon.mqttClient import MqttService

from . import rede

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("wifi")

# --- Configuração ---
SERVICO = "wifi"
WIFI_IFACE = os.environ.get("WIFI_IFACE", "wlan0")
MQTT_HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
HEARTBEAT_INTERVALO_S = float(os.environ.get("HEARTBEAT_INTERVALO_S", "10"))

parar = False


def tratarSinal(signum, frame) -> None:
    global parar
    logger.info("Sinal %s recebido; encerrando com elegância...", signum)
    parar = True


def publicarStatusWifi(mqttSvc: MqttService, resposta: dict[str, Any]) -> None:
    """Espelha no MQTT o estado da conexão após um conectar/status bem-sucedido."""
    if not resposta.get("ok") or resposta.get("acao") not in ("conectar", "status"):
        return
    mqttSvc.publishJson(
        topics.SISTEMA_WIFI,
        {
            "conectado": resposta.get("conectado", True),
            "ssid": resposta.get("ssid"),
            "ip": resposta.get("ip"),
            "ts": time.time(),
        },
        qos=1,
        retain=True,
    )


def criarFila() -> queue.Queue:
    # Curta: quem aperta "conectar" dez vezes não quer dez conexões em fila.
    return queue.Queue(maxsize=4)


def aoReceberComando(fila: queue.Queue, topico: str, comando: dict[str, Any]) -> None:
    """Handler de robo/wifi/comando: só enfileira.

    Roda na thread de rede do paho. O `nmcli` leva até um minuto, e nesse tempo
    ela não responderia ao broker, que daria o serviço por morto.
    """
    try:
        fila.put_nowait(comando)
    except queue.Full:
        logger.warning("Já há comandos de wifi demais esperando; ignorando este.")


def aplicarProximo(mqttSvc: MqttService, fila: queue.Queue, espera: float) -> bool:
    """Aplica o próximo comando e publica o estado. `False` se não havia nenhum."""
    try:
        comando = fila.get(timeout=espera) if espera else fila.get_nowait()
    except queue.Empty:
        return False
    resposta = rede.processar(comando, WIFI_IFACE)
    if resposta.get("ok"):
        logger.info("Comando wifi '%s' aplicado: %s", resposta.get("acao"), resposta)
    else:
        logger.warning("Comando wifi falhou: %s", resposta)
    publicarStatusWifi(mqttSvc, resposta)
    return True


def publicarEstadoInicial(mqttSvc: MqttService) -> None:
    """Estado da rede ao subir. `processar` não levanta se o nmcli falhar."""
    publicarStatusWifi(mqttSvc, rede.processar({"acao": "status"}, WIFI_IFACE))


def main() -> None:
    signal.signal(signal.SIGINT, tratarSinal)
    signal.signal(signal.SIGTERM, tratarSinal)

    mqttSvc = MqttService(
        clientId=SERVICO,
        host=MQTT_HOST,
        port=MQTT_PORT,
        heartbeatTopic=topics.heartbeat(SERVICO),
    )
    fila = criarFila()
    mqttSvc.on(
        topics.WIFI_COMANDO,
        lambda topico, msg: aoReceberComando(fila, topico, msg),
    )
    mqttSvc.start()
    logger.info("Serviço wifi no ar; aguardando comandos em %s.", topics.WIFI_COMANDO)

    # Ao subir, publica o estado atual da rede (útil para o dashboard/nuvem).
    publicarEstadoInicial(mqttSvc)

    proximoHeartbeat = 0.0
    try:
        while not parar:
            agora = time.monotonic()
            if agora >= proximoHeartbeat:
                mqttSvc.publishJson(
                    topics.heartbeat(SERVICO),
                    {"servico": SERVICO, "status": "online", "ts": time.time()},
                    qos=0,
                    retain=True,
                )
                proximoHeartbeat = agora + HEARTBEAT_INTERVALO_S
            aplicarProximo(mqttSvc, fila, espera=0.5)
    finally:
        mqttSvc.stop()


if __name__ == "__main__":
    main()
