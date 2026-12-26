"""O log do roteador não pode guardar credencial nem o que a pessoa falou."""

from __future__ import annotations

import unittest

from orquestrador.main import aoReceberComando


class MqttFalso:
    def __init__(self) -> None:
        self.publicado: list[tuple[str, dict]] = []

    def publishJson(self, topico, payload, qos=0, retain=False) -> None:
        self.publicado.append((topico, payload))


class TestSegredoForaDoLog(unittest.TestCase):
    def registrar(self, comando) -> tuple[str, MqttFalso]:
        mqttSvc = MqttFalso()
        with self.assertLogs(level="DEBUG") as log:
            aoReceberComando(mqttSvc, "robo/comando/entrada", comando)
        return "\n".join(log.output), mqttSvc

    def testSenhaDoWifiChegaAoServicoMasNaoAoLog(self):
        for campo in ("senha", "password"):
            with self.subTest(campo=campo):
                texto, mqttSvc = self.registrar(
                    {"tipo": "wifi", "acao": "conectar", "ssid": "casa", campo: "SENTINELA"}
                )
                self.assertEqual(mqttSvc.publicado[0][1][campo], "SENTINELA")
                self.assertNotIn("SENTINELA", texto)
                self.assertIn("robo/wifi/comando", texto)

    def testComandoRecusadoTambemNaoVazaOConteudo(self):
        for comando in (
            {"tipo": "voz", "senha": "SENTINELA"},
            {"tipo": "rota", "acao": "inicio", "senha": "SENTINELA"},
            {"tipo": "rota", "acao": "ponto", "senha": "SENTINELA"},
            {"tipo": {"senha": "SENTINELA"}},
            {"cmd": {"senha": "SENTINELA"}},
            ["SENTINELA"],
        ):
            with self.subTest(comando=comando):
                self.assertNotIn("SENTINELA", self.registrar(comando)[0])


if __name__ == "__main__":
    unittest.main()
