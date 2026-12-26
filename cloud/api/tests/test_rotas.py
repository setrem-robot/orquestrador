"""As rotas vistas de fora: o que o app e o site mandam e recebem por HTTP."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from fastapi.testclient import TestClient

from app import main, seguranca

AGORA = datetime.now(tz=timezone.utc)
COM_TOKEN = {"Authorization": "Bearer token-de-teste"}


class RotasBase(unittest.TestCase):
    def setUp(self) -> None:
        self.cliente = TestClient(main.app, raise_server_exceptions=False)
        remendo = mock.patch.object(seguranca, "TOKEN", "token-de-teste")
        remendo.start()
        self.addCleanup(remendo.stop)

    def comBanco(self, consultar):
        remendo = mock.patch.object(main.banco, "consultar", consultar)
        remendo.start()
        self.addCleanup(remendo.stop)


class TestPaginacaoDeEventos(RotasBase):
    def testASegundaPaginaContinuaDeOndeAPrimeiraParou(self):
        linhas = [
            (AGORA - timedelta(minutes=i), "sistema", "robo/telemetria/sistema", {"i": i})
            for i in range(4)
        ]

        def consultar(sql, parametros):
            *corte, limite = parametros
            visiveis = [li for li in linhas if not corte or li[0] < corte[0]]
            return visiveis[:limite]

        self.comBanco(consultar)

        def pagina(**extra):
            r = self.cliente.get("/v1/eventos", params={"limite": 2, **extra}, headers=COM_TOKEN)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()

        primeira = pagina()
        segunda = pagina(antes_de=primeira["proximo_antes_de"])
        self.assertEqual([e["dados"]["i"] for e in primeira["eventos"]], [0, 1])
        self.assertEqual([e["dados"]["i"] for e in segunda["eventos"]], [2, 3])


class TestNomesDosParametros(RotasBase):
    def testSaoOsQueOAppInstaladoManda(self):
        caminhos = main.app.openapi()["paths"]

        def nomes(rota):
            return {p["name"] for p in caminhos[rota]["get"]["parameters"] if p["in"] == "query"}

        self.assertEqual(nomes("/v1/eventos"), {"tipo", "limite", "antes_de"})
        self.assertEqual(nomes("/v1/trajeto"), {"desde", "ate", "limite"})
        self.assertEqual(nomes("/v1/serie/{tipo}"), {"campo", "intervalo", "desde", "ate"})


if __name__ == "__main__":
    unittest.main()
