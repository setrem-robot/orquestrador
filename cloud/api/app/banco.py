"""Conexão com o TimescaleDB.

Um pool, e não uma conexão só: a API responde a vários celulares e à landing
page ao mesmo tempo, e uma conexão única serializaria tudo numa fila. O pool
também resolve o caso em que o Postgres reinicia embaixo da API — a conexão
morta é descartada e a próxima requisição pega uma nova, sem ninguém precisar
reiniciar o container.

A API abre o banco **somente para leitura**. Ver `docs/setup-cloud.md` para
criar o usuário `robo_leitura`: é o que garante que uma falha aqui não possa
apagar histórico, por mais que a rota tenha bug.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Any, Iterator

from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

logger = logging.getLogger("api.banco")

#: Teto de tempo de uma consulta. Um gráfico que demorasse mais que isto seria
#: uma pergunta grande demais, e é melhor devolver erro do que prender uma
#: conexão do pool enquanto o celular já desistiu.
TIMEOUT_CONSULTA_MS = 8000

# `make_conninfo` e não texto colado à mão: ele põe as aspas e os escapes, então
# senha com espaço ou aspas funciona, e o espaço de `-c statement_timeout` também.
#
# O teto de tempo entra na própria conexão, e não num `SET LOCAL` por cursor: com
# `autocommit=True` cada comando é a sua transação, e o `SET LOCAL` acabava antes
# da consulta seguinte. Aqui ele vale para toda conexão que o pool abrir.
CONNINFO = make_conninfo(
    host=os.environ.get("PGHOST", "timescaledb"),
    port=os.environ.get("PGPORT", "5432"),
    user=os.environ.get("PGUSER", "robo"),
    password=os.environ.get("PGPASSWORD", ""),
    dbname=os.environ.get("PGDATABASE", "robo"),
    options=f"-c statement_timeout={TIMEOUT_CONSULTA_MS}",
)

#: Quantas conexões manter. Quatro cobre com folga um punhado de celulares e a
#: landing page: cada consulta dura milissegundos, então elas se revezam.
POOL_MIN = 1
POOL_MAX = 4

class Banco:
    """Pool de conexões, aberto sob demanda.

    Não conecta no `__init__`: a API precisa subir mesmo com o banco fora do ar
    — respondendo `/saude` com o problema — em vez de morrer no arranque e
    deixar o container em laço de reinício, que é onde ninguém lê o motivo.
    """

    def __init__(self, conninfo: str = CONNINFO) -> None:
        self.pool = ConnectionPool(
            conninfo,
            min_size=POOL_MIN,
            max_size=POOL_MAX,
            open=False,
            kwargs={"autocommit": True},
            # Testa a conexão antes de entregar: sem isto, o primeiro pedido
            # depois de o Postgres reiniciar pegava uma conexão morta.
            check=ConnectionPool.check_connection,
        )
        self.aberto = False

    def abrir(self) -> None:
        if self.aberto:
            return
        # `wait=False`: se o banco ainda não subiu, as primeiras requisições
        # falham com uma mensagem clara em vez de o arranque inteiro travar.
        self.pool.open(wait=False)
        self.aberto = True

    def fechar(self) -> None:
        if self.aberto:
            self.pool.close()
            self.aberto = False

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        # O `statement_timeout` vem do `CONNINFO`, e não de um `SET` aqui —
        # ver o comentário lá em cima sobre por que `SET LOCAL` não valia.
        with self.pool.connection(timeout=5.0) as conexao:
            with conexao.cursor() as cur:
                yield cur

    def consultar(self, sql: str, parametros: tuple = ()) -> list[tuple]:
        """Roda uma consulta de `consultas.py` e devolve as linhas."""
        with self.cursor() as cur:
            cur.execute(sql, parametros)
            return cur.fetchall()

    def estaDePe(self) -> tuple[bool, str]:
        """Se dá para falar com o banco agora. Usado por `/saude`."""
        try:
            with self.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return True, ""
        except Exception as exc:
            # Amplo de propósito: o healthcheck existe justamente para relatar
            # o que quebrou, e não para quebrar junto.
            logger.warning("banco indisponível: %s", exc)
            return False, str(exc)[:200]
