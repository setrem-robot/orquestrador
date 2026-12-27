"""O ingestor sem broker e sem banco: o que ele grava, descarta e sobrevive.

    cd cloud/ingestor && python -m unittest discover -s tests
"""

from __future__ import annotations

import importlib
import json
import os
import socket
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main as ingestor  # noqa: E402


class ConexaoFalsa:
    """Faz o papel do psycopg: anota o que gravaria, ou levanta `erro`."""

    def __init__(self, erro: Exception | None = None) -> None:
        self.erro = erro
        self.gravados: list[tuple] = []
        self.fechada = False

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, registro):
        if self.erro:
            raise self.erro
        self.gravados.append(registro)

    def close(self):
        self.fechada = True


class IngestorBase(unittest.TestCase):
    def montar(self, *conexoes: ConexaoFalsa) -> ingestor.Ingestor:
        remendo = mock.patch.object(ingestor, "conectarBanco", side_effect=conexoes)
        self.conectar = remendo.start()
        self.addCleanup(remendo.stop)
        return ingestor.Ingestor()

    def receber(self, alvo: ingestor.Ingestor, payload, topico="robo/telemetria/sistema") -> None:
        cru = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        alvo.onMessage(None, None, SimpleNamespace(topic=topico, payload=cru))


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
        return conexao.gravados[0][0].timestamp()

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
