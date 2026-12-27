"""ingestor cloud — broker MQTT remoto -> TimescaleDB.

Roda na MESMA VM do broker remoto. Assina robo/telemetria/# (tudo que a
bridge do Pi replicou para a nuvem) e grava cada mensagem numa hypertable do
TimescaleDB. É o ponto onde a telemetria efêmera vira histórico consultável.

Mantém-se deliberadamente independente da lib roboCommon do Pi: a nuvem é um
ecossistema separado e auto-contido. A única "interface" compartilhada é o
nome do tópico (robo/telemetria/<tipo>), que é estável.

Configuração por variáveis de ambiente:
    MQTT_HOST       (default mosquitto)        broker remoto na rede do compose
    MQTT_PORT       (default 1883)
    MQTT_USERNAME   (obrigatório; broker remoto exige autenticação)
    MQTT_PASSWORD   (obrigatório)
    MQTT_TOPIC      (default robo/telemetria/#)
    PGHOST          (default timescaledb)
    PGPORT          (default 5432)
    PGUSER          (default robo)
    PGPASSWORD      (obrigatório)
    PGDATABASE      (default robo)
    LOG_LEVEL       (default INFO)
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import psycopg
from psycopg.conninfo import make_conninfo

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ingestor")

# --- Configuração ---
MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USERNAME = os.environ.get("MQTT_USERNAME")
MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD")
MQTT_TOPIC = os.environ.get("MQTT_TOPIC", "robo/telemetria/#")

PG_CONNINFO = make_conninfo(
    host=os.environ.get("PGHOST", "timescaledb"),
    port=os.environ.get("PGPORT", "5432"),
    user=os.environ.get("PGUSER", "robo"),
    password=os.environ.get("PGPASSWORD", ""),
    dbname=os.environ.get("PGDATABASE", "robo"),
)

# O broker entrega de novo o que foi gravado e não deu tempo de confirmar, e as
# retidas a cada conexão. Igual em tudo é a mesma leitura; mesmo `ts` com payload
# diferente são duas. Não é um índice único porque ele não pode ser criado num
# banco que já tem repetidas. Só vale para quem carimba o `ts`: sem ele, o horário
# é o da chegada, e cada entrega tem o seu.
INSERT_SQL = """
    INSERT INTO telemetria (ts, tipo, topico, payload)
    SELECT %(ts)s::timestamptz, %(tipo)s::text, %(topico)s::text, %(payload)s::jsonb
    WHERE NOT EXISTS (
        SELECT 1 FROM telemetria
        WHERE ts = %(ts)s::timestamptz
          AND topico = %(topico)s::text
          AND payload = %(payload)s::jsonb
    )
"""

#: Faixa de `ts` em que dá para acreditar. Antes dela é relógio que nunca foi
#: acertado; depois, relógio adiantado, e a leitura passaria por "a última" até
#: a data chegar, escondendo todas as verdadeiras. A folga cobre desvio normal.
TS_MINIMO = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
FOLGA_FUTURO_S = 300

#: O Mosquitto entrega no máximo 20 mensagens sem confirmação: esperar por mais
#: que isso num lote seria esperar para sempre.
LOTE_MAXIMO = 20

ESPERA_BANCO_S = 3


def conectarBanco() -> psycopg.Connection:
    """Abre a conexão com o TimescaleDB, esperando o banco subir.

    No `docker compose up` o ingestor pode iniciar antes do banco aceitar
    conexões (mesmo com depends_on/healthcheck há a janela do init SQL).
    """
    while True:
        try:
            conn = psycopg.connect(PG_CONNINFO, autocommit=True)
            logger.info("Conectado ao TimescaleDB.")
            return conn
        except psycopg.OperationalError as exc:
            logger.warning("Banco indisponível (%s). Nova tentativa em %ss.", exc, ESPERA_BANCO_S)
            time.sleep(ESPERA_BANCO_S)


def tipoDoTopico(topico: str) -> str:
    """Extrai o <tipo> de robo/telemetria/<tipo> (último segmento)."""
    return topico.rsplit("/", 1)[-1] or "desconhecido"


def timestampDoPayload(payload: dict) -> datetime:
    """Usa o campo 'ts' (epoch em segundos) do payload, se presente e válido.

    Preferimos o instante em que o dado foi GERADO no robô; só caímos para o
    horário de chegada (now) quando o produtor não carimbou o tempo, ou
    carimbou um instante impossível.
    """
    ts = payload.get("ts")
    if isinstance(ts, (int, float)) and TS_MINIMO <= ts <= time.time() + FOLGA_FUTURO_S:
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    return datetime.now(tz=timezone.utc)


def registroDaMensagem(message: mqtt.MQTTMessage) -> dict | None:
    """A linha a gravar, ou None se a mensagem não serve."""
    try:
        payload = json.loads(message.payload.decode("utf-8"))
    except (ValueError, RecursionError):
        # ValueError cobre JSON e UTF-8 inválidos e inteiro gigante demais.
        logger.warning("Mensagem ignorada (JSON inválido) em %s.", message.topic)
        return None
    if not isinstance(payload, dict):
        logger.warning("Payload ignorado (não é objeto) em %s.", message.topic)
        return None
    return {
        "ts": timestampDoPayload(payload),
        "tipo": tipoDoTopico(message.topic),
        "topico": message.topic,
        "payload": json.dumps(payload),
    }


def culpaDaMensagem(exc: psycopg.Error) -> bool:
    """O banco recusou o conteúdo (NaN, \\u0000, grande demais), e não caiu.

    Repetir não adianta nesses casos. Em todos os outros (banco fora, disco
    cheio, tabela que falta) a mensagem é boa e vale esperar.
    """
    return isinstance(exc, (psycopg.DataError, psycopg.IntegrityError)) or (
        exc.sqlstate or ""
    ).startswith("54")


class Ingestor:
    """A thread do paho recebe e enfileira; a principal grava e só então confirma.

    Cada commit custa uma ida ao disco. Enquanto ela acontece, chegam as
    próximas mensagens, e vão todas juntas no commit seguinte. Com uma mensagem
    por vez nada muda: o lote tem uma linha e não espera por outra.
    """

    def __init__(self) -> None:
        self.conn = conectarBanco()
        self.fila: queue.SimpleQueue = queue.SimpleQueue()
        #: Quantas vezes já conectou ao broker. Ver `processar`.
        self.sessao = 0
        # Sessão persistente: o broker guarda o que chegar enquanto o ingestor não
        # voltou. Limpa, a fila que a bridge entrega antes dele se perderia.
        # manual_ack: ele também guarda o que ainda não foi gravado.
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="ingestor",
            clean_session=False,
            manual_ack=True,
        )
        if MQTT_USERNAME:
            self.client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client.on_connect = self.onConnect
        self.client.on_message = self.onMessage

    def onConnect(self, client, userdata, flags, reasonCode, properties):
        if reasonCode != 0:
            logger.error("Falha ao conectar no broker remoto (rc=%s).", reasonCode)
            return
        self.sessao += 1
        logger.info("Conectado ao broker remoto; assinando %s", MQTT_TOPIC)
        client.subscribe(MQTT_TOPIC, qos=1)

    def onMessage(self, client, userdata, message):
        self.fila.put((self.sessao, message))

    def proximoLote(self) -> list[tuple[int, mqtt.MQTTMessage]]:
        """Espera uma mensagem e leva junto as que já tiverem chegado."""
        lote = [self.fila.get()]
        while len(lote) < LOTE_MAXIMO:
            try:
                lote.append(self.fila.get_nowait())
            except queue.Empty:
                break
        return lote

    def processar(self, lote: list[tuple[int, mqtt.MQTTMessage]]) -> None:
        registros = [r for _, m in lote if (r := registroDaMensagem(m)) is not None]
        if registros:
            self.gravar(registros)
        for sessao, message in lote:
            # O número da mensagem só vale na conexão em que ela chegou. Se caiu
            # no meio, o broker entrega de novo e a confirmação sai na outra vez.
            if sessao == self.sessao:
                self.client.ack(message.mid, message.qos)

    def gravar(self, registros: list[dict]) -> None:
        """Volta quando está tudo no disco, menos o que o banco recusou."""
        while True:
            try:
                with self.conn.transaction(), self.conn.cursor() as cur:
                    cur.executemany(INSERT_SQL, registros)
                logger.debug("Gravadas: %d", len(registros))
                return
            except psycopg.Error as exc:
                if culpaDaMensagem(exc):
                    if len(registros) == 1:
                        logger.error(
                            "Mensagem recusada pelo banco em %s: %s", registros[0]["topico"], exc
                        )
                        return
                    break
                logger.warning("Erro ao gravar: %s. Reconectando ao banco...", exc)
                self.conn.close()
                time.sleep(ESPERA_BANCO_S)
                self.conn = conectarBanco()
        # Uma recusada desfaz o lote inteiro: uma a uma, só ela fica de fora.
        for registro in registros:
            self.gravar([registro])

    def run(self) -> None:
        self.client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
        # loop_start cuida da reconexão automática ao broker, em outra thread.
        self.client.loop_start()
        while True:
            self.processar(self.proximoLote())


def derrubarProcesso(args: threading.ExceptHookArgs) -> None:
    """Sem a thread do paho o processo ficaria de pé sem receber nada.

    Caindo, o Docker sobe outro, e o broker entrega de novo o que faltou gravar.
    """
    logger.critical(
        "Thread morreu", exc_info=(args.exc_type, args.exc_value, args.exc_traceback)
    )
    os._exit(1)


def main() -> None:
    threading.excepthook = derrubarProcesso
    Ingestor().run()


if __name__ == "__main__":
    main()
