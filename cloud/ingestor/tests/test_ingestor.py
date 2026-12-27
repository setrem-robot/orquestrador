"""O ingestor sem broker e sem banco: o que ele grava, descarta e sobrevive.

    cd cloud/ingestor && python -m unittest discover -s tests
"""

from __future__ import annotations

import importlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main as ingestor  # noqa: E402


class ConexaoFalsa:
    """Faz o papel do psycopg: grava de uma vez no fim da transação, ou nada.

    `erro` levanta sempre; `recusa` é o trecho de payload que o banco não aceita.
    """

    def __init__(self, erro: Exception | None = None, recusa: str | None = None) -> None:
        self.erro = erro
        self.recusa = recusa
        self.gravados: list[dict] = []
        self.commits = 0
        self.fechada = False

    @contextmanager
    def transaction(self):
        self.pendentes: list[dict] = []
        yield
        self.gravados += self.pendentes
        self.commits += 1

    @contextmanager
    def cursor(self):
        yield self

    def executemany(self, sql, registros):
        if self.erro:
            raise self.erro
        for registro in registros:
            if self.recusa and self.recusa in registro["payload"]:
                raise psycopg.errors.InvalidTextRepresentation(self.recusa)
            self.pendentes.append(registro)

    def close(self):
        self.fechada = True


class IngestorBase(unittest.TestCase):
    def montar(self, *conexoes: ConexaoFalsa) -> ingestor.Ingestor:
        remendo = mock.patch.object(ingestor, "conectarBanco", side_effect=conexoes)
        self.conectar = remendo.start()
        self.addCleanup(remendo.stop)
        pausa = mock.patch.object(ingestor, "ESPERA_BANCO_S", 0)
        pausa.start()
        self.addCleanup(pausa.stop)
        alvo = ingestor.Ingestor()
        self.confirmadas: list[int] = []
        alvo.client.ack = lambda mid, qos: self.confirmadas.append(mid)
        return alvo

    def chegar(self, alvo: ingestor.Ingestor, *payloads, topico="robo/telemetria/sistema") -> None:
        for payload in payloads:
            self.mid = getattr(self, "mid", 0) + 1
            cru = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            alvo.onMessage(
                None, None, SimpleNamespace(topic=topico, payload=cru, mid=self.mid, qos=1)
            )

    def receber(self, alvo: ingestor.Ingestor, payload) -> None:
        self.chegar(alvo, payload)
        alvo.processar(alvo.proximoLote())


class TestMensagemMalformada(IngestorBase):
    def testNenhumaDerrubaOProcesso(self):
        # O paho não segura exceção de callback: o que escapar daqui mata o
        # serviço, e com a mensagem retida no broker ele morre a cada reinício.
        conexao = ConexaoFalsa()
        alvo = self.montar(conexao)
        for nome, cru in {
            "não é JSON": b"{",
            "não é UTF-8": b"\xff",
            "não é objeto": b"[1]",
            "inteiro de 5000 dígitos": b'{"a":' + b"9" * 5000 + b"}",
            "aninhada demais": b'{"a":' + b"[" * 200_000 + b"]" * 200_000 + b"}",
        }.items():
            with self.subTest(nome):
                self.receber(alvo, cru)
        self.assertEqual(conexao.gravados, [])
        self.receber(alvo, {"a": 1})
        self.assertEqual(len(conexao.gravados), 1, "a mensagem boa seguinte é gravada")

    def testPayloadQueOBancoRecusaNaoCustaAConexao(self):
        conexao = ConexaoFalsa(erro=psycopg.errors.InvalidTextRepresentation("NaN"))
        alvo = self.montar(conexao)
        self.receber(alvo, b'{"a": NaN}')
        self.assertFalse(conexao.fechada)
        self.assertEqual(self.conectar.call_count, 1)

    def testQuedaDoBancoReconectaETentaDeNovo(self):
        caida, nova = ConexaoFalsa(erro=psycopg.OperationalError("caiu")), ConexaoFalsa()
        alvo = self.montar(caida, nova)
        self.receber(alvo, {"a": 1})
        self.assertTrue(caida.fechada)
        self.assertEqual(len(nova.gravados), 1)


class TestLote(IngestorBase):
    def testAFilaViraUmCommitPorLote(self):
        conexao = ConexaoFalsa()
        alvo = self.montar(conexao)
        self.chegar(alvo, *({"n": n} for n in range(45)))
        for _ in range(3):
            alvo.processar(alvo.proximoLote())
        self.assertEqual(conexao.commits, 3)
        self.assertEqual([json.loads(r["payload"])["n"] for r in conexao.gravados], list(range(45)))
        self.assertEqual(self.confirmadas, list(range(1, 46)))

    def testLoteNaoPassaDoQueOBrokerEntregaSemConfirmacao(self):
        alvo = self.montar(ConexaoFalsa())
        self.chegar(alvo, *({} for _ in range(30)))
        self.assertEqual(len(alvo.proximoLote()), 20)

    def testSoConfirmaDepoisDoCommit(self):
        conexao = ConexaoFalsa()
        alvo = self.montar(conexao)
        alvo.client.ack = lambda mid, qos: self.confirmadas.append((mid, conexao.commits))
        self.receber(alvo, {"a": 1})
        self.assertEqual(self.confirmadas, [(1, 1)])

    def testUmaRecusadaNaoLevaAsOutras(self):
        conexao = ConexaoFalsa(recusa="NaN")
        alvo = self.montar(conexao)
        self.chegar(alvo, {"n": 0}, b'{"n": NaN}', {"n": 2}, b"{", {"n": 4})
        alvo.processar(alvo.proximoLote())
        self.assertEqual([json.loads(r["payload"])["n"] for r in conexao.gravados], [0, 2, 4])
        self.assertFalse(conexao.fechada)
        # A inválida também: sem confirmação ela voltaria a cada conexão.
        self.assertEqual(self.confirmadas, [1, 2, 3, 4, 5])

    def testBancoForaPorMuitoTempoNaoDescarta(self):
        fora = [ConexaoFalsa(erro=psycopg.OperationalError("caiu")) for _ in range(5)]
        nova = ConexaoFalsa()
        alvo = self.montar(*fora, nova)
        self.chegar(alvo, {"n": 0}, {"n": 1})
        alvo.processar(alvo.proximoLote())
        self.assertEqual(len(nova.gravados), 2)
        self.assertEqual(self.confirmadas, [1, 2])

    def testNaoConfirmaNaConexaoErrada(self):
        # O número é do broker, por conexão: numa sessão nova, o mesmo número
        # pode ser de outra mensagem, ainda não gravada.
        conexao = ConexaoFalsa()
        alvo = self.montar(conexao)
        alvo.client.subscribe = mock.Mock()
        alvo.onConnect(alvo.client, None, None, 0, None)
        self.chegar(alvo, {"n": 0})
        alvo.onConnect(alvo.client, None, None, 0, None)
        self.chegar(alvo, {"n": 1})
        alvo.processar(alvo.proximoLote())
        self.assertEqual(len(conexao.gravados), 2)
        self.assertEqual(self.confirmadas, [2])


class TestRepetida(unittest.TestCase):
    """O INSERT de verdade, num SQLite: só a sintaxe do Postgres é trocada.

    O SQLite compara o payload como texto; o Postgres, como JSONB.
    """

    def gravar(self, *mensagens: tuple[str, dict]) -> int:
        banco = sqlite3.connect(":memory:")
        self.addCleanup(banco.close)
        banco.execute("CREATE TABLE telemetria (ts, tipo, topico, payload)")
        sql = re.sub(r"%\((\w+)\)s", r":\1", re.sub(r"::\w+", "", ingestor.INSERT_SQL))
        for topico, payload in mensagens:
            registro = ingestor.registroDaMensagem(
                SimpleNamespace(topic=topico, payload=json.dumps(payload).encode())
            )
            banco.execute(sql, registro | {"ts": registro["ts"].isoformat()})
        return banco.execute("SELECT count(*) FROM telemetria").fetchone()[0]

    def testEntregueDeNovoNaoRepete(self):
        leitura = ("robo/telemetria/gps", {"ts": time.time(), "lat": -27.7})
        self.assertEqual(self.gravar(leitura, leitura, leitura), 1)

    def testMesmoInstanteComOutroConteudoFica(self):
        ts = time.time()
        self.assertEqual(
            self.gravar(
                ("robo/telemetria/gps", {"ts": ts, "lat": 1}),
                ("robo/telemetria/gps", {"ts": ts, "lat": 2}),
                ("robo/telemetria/gps2", {"ts": ts, "lat": 1}),
            ),
            3,
        )


class TestThread(unittest.TestCase):
    def testThreadMortaDerrubaOProcesso(self):
        codigo = (
            "import main, threading\n"
            "class Falso:\n"
            "    def run(self):\n"
            "        t = threading.Thread(target=lambda: 1 / 0); t.start(); t.join()\n"
            "main.Ingestor = Falso\n"
            "main.main()\n"
        )
        feito = subprocess.run(
            [sys.executable, "-c", codigo], cwd=ingestor.__file__.rsplit("/", 1)[0],
            capture_output=True, timeout=30,
        )
        self.assertEqual(feito.returncode, 1)
        self.assertIn(b"ZeroDivisionError", feito.stderr)


class TestSessao(IngestorBase):
    def testPedeSessaoPersistenteAoBroker(self):
        # Com sessão limpa, o broker descarta o que a bridge entrega antes de o
        # ingestor voltar a assinar. Lê o CONNECT que sai de verdade no socket.
        with socket.create_server(("127.0.0.1", 0)) as servidor:
            servidor.settimeout(5)
            cliente = self.montar(ConexaoFalsa()).client
            cliente.connect(*servidor.getsockname())
            conexao, _ = servidor.accept()
            with conexao:
                conexao.settimeout(5)
                pacote = conexao.recv(1024)
            cliente.disconnect()
        fim = pacote.index(b"MQTT") + 4
        self.assertFalse(pacote[fim + 1] & 0x02, "clean session desligado")
        self.assertIn(b"ingestor", pacote[fim:], "client_id fixo, para o broker reconhecer a sessão")


class TestConninfo(unittest.TestCase):
    SENHA = "tem espaço, 'aspas' e \\ barra"

    def testSenhaComEspacoEAspas(self):
        self.addCleanup(importlib.reload, ingestor)
        with mock.patch.dict(os.environ, {"PGPASSWORD": self.SENHA}):
            conninfo = importlib.reload(ingestor).PG_CONNINFO
        self.assertEqual(psycopg.conninfo.conninfo_to_dict(conninfo)["password"], self.SENHA)


class TestHorario(IngestorBase):
    def gravado(self, payload) -> float:
        conexao = ConexaoFalsa()
        self.receber(self.montar(conexao), payload)
        return conexao.gravados[0]["ts"].timestamp()

    def testValeOHorarioDoRobo(self):
        # Inclusive o que ficou horas na fila da bridge e subiu atrasado.
        antigo = time.time() - 14 * 3600
        self.assertAlmostEqual(self.gravado({"ts": antigo}), antigo, places=3)

    def testHorarioImpossivelViraOHorarioDeChegada(self):
        # Um `ts` no futuro seria "o último" até a data chegar, escondendo
        # todas as leituras de verdade.
        for ts in (time.time() + 86400, 0, -1, 1e400, True, "ontem", None):
            with self.subTest(ts=ts):
                cru = json.dumps({"ts": ts}).replace("Infinity", "1e400").encode()
                self.assertAlmostEqual(self.gravado(cru), time.time(), delta=5)

    def testRelogioPoucoAdiantadoEAceito(self):
        ts = time.time() + 60
        self.assertAlmostEqual(self.gravado({"ts": ts}), ts, places=3)


if __name__ == "__main__":
    unittest.main()
