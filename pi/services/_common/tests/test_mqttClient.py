"""Testes de mqttClient.py com o cliente paho de verdade, sem broker.

Criar o `MqttService` parece pouco para um teste, e foi o que faltou: um nome
de argumento errado na chamada ao paho impedia os cinco serviços de subir, e
nenhuma suíte via, porque todas testavam só a lógica pura.
"""

from __future__ import annotations

import unittest

import paho.mqtt.client as mqtt

from roboCommon import topics
from roboCommon.mqttClient import MqttService


class TestClienteDeVerdade(unittest.TestCase):
    def testCriaOClientePahoComOIdDoServico(self):
        servico = MqttService(clientId="motores", heartbeatTopic=topics.heartbeat("motores"))
        self.assertIsInstance(servico.client, mqtt.Client)
        self.assertEqual(servico.client._client_id, b"motores")

    def testAceitaUsuarioESenha(self):
        MqttService(clientId="x", username="robo", password="segredo")

    def testSubirSemBrokerNaoDerruba(self):
        # Porta 1: ninguém escuta. O cliente tenta de novo sozinho.
        servico = MqttService(clientId="x", port=1)
        servico.start()
        servico.stop()


class TestMensagens(unittest.TestCase):
    def receber(self, topico: str, *, retida: bool) -> list:
        recebidas: list = []
        servico = MqttService(clientId="x")
        servico.on(topico, lambda t, msg: recebidas.append(msg))
        mensagem = mqtt.MQTTMessage(topic=topico.encode())
        mensagem.payload = b'{"acao": "frente"}'
        mensagem.retain = retida
        servico.onMessage(servico.client, None, mensagem)
        return recebidas

    def testComandoRetidoEIgnorado(self):
        # Retido, ele seria executado de novo a cada reconexão.
        for topico in (topics.COMANDO_ENTRADA, topics.MOTORES_COMANDO, topics.WIFI_COMANDO):
            with self.subTest(topico=topico):
                self.assertEqual(self.receber(topico, retida=True), [])
                self.assertEqual(len(self.receber(topico, retida=False)), 1)

    def testEstadoRetidoContinuaChegando(self):
        self.assertEqual(len(self.receber(topics.GPS_POSICAO, retida=True)), 1)


if __name__ == "__main__":
    unittest.main()
