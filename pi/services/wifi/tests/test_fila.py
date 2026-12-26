"""O `nmcli` pode levar um minuto; a thread do MQTT não pode esperar por ele.

Parada ali, ela deixa de responder ao broker, que derruba o serviço em 45 s.
"""

from __future__ import annotations

import threading
import unittest
from unittest import mock

from wifi import main


class TestFilaDeComandos(unittest.TestCase):
    def setUp(self):
        self.publicado: list[dict] = []
        self.mqttSvc = mock.Mock()
        self.mqttSvc.publishJson.side_effect = lambda t, p, **k: self.publicado.append(p)

    def testReceberNaoEsperaONmcli(self):
        fila = main.criarFila()
        with mock.patch.object(main.rede, "processar", side_effect=AssertionError("rodou na thread do MQTT")):
            main.aoReceberComando(fila, "robo/wifi/comando", {"acao": "status"})
        self.assertEqual(fila.qsize(), 1)

    def testQuemAplicaEOLaco(self):
        fila = main.criarFila()
        main.aoReceberComando(fila, "robo/wifi/comando", {"acao": "conectar", "ssid": "casa"})
        threads: list[str] = []

        def processar(comando, iface):
            threads.append(threading.current_thread().name)
            return {"ok": True, "acao": "conectar", "ssid": comando["ssid"], "conectado": True, "ip": "10.0.0.2"}

        with mock.patch.object(main.rede, "processar", side_effect=processar):
            self.assertTrue(main.aplicarProximo(self.mqttSvc, fila, espera=0))
            self.assertFalse(main.aplicarProximo(self.mqttSvc, fila, espera=0))
        self.assertEqual(threads, [threading.current_thread().name])
        self.assertEqual(self.publicado[0]["ssid"], "casa")

    def testFilaCheiaDescartaSemTravar(self):
        fila = main.criarFila()
        for _ in range(50):
            main.aoReceberComando(fila, "robo/wifi/comando", {"acao": "status"})
        self.assertLess(fila.qsize(), 50)

    def testSemNmcliOServicoContinuaDePe(self):
        with mock.patch.object(main.rede, "runNmcli", side_effect=main.rede.ErroRede("sem nmcli")):
            main.publicarEstadoInicial(self.mqttSvc)
        self.assertEqual(self.publicado, [])


if __name__ == "__main__":
    unittest.main()
