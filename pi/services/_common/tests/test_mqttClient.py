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


if __name__ == "__main__":
    unittest.main()
