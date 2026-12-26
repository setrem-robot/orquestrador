"""As rotas vistas de fora: o que o app e o site mandam e recebem por HTTP."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import psycopg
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


class TestDemonstracaoVemMarcada(RotasBase):
    """Dado gerado pelos scripts não pode sair com cara de dado do robô."""

    def testNoTrajetoPublico(self):
        ponto = {"lat": -27.77, "lon": -54.24, "fix": True}
        self.comBanco(lambda *_: [(AGORA, {**ponto, "demo": True}), (AGORA, ponto)])
        pontos = self.cliente.get("/v1/publico/trajeto").json()["pontos"]
        self.assertEqual([p["demo"] for p in pontos], [True, False])

    def testNoResumoPublico(self):
        main.cacheResumo.valor = None
        self.addCleanup(setattr, main.cacheResumo, "valor", None)
        self.comBanco(lambda *_: [("gps", 5, AGORA, True), ("sistema", 9, AGORA, None)])
        tipos = self.cliente.get("/v1/publico/resumo").json()["tipos"]
        self.assertEqual([t["demo"] for t in tipos], [True, False])


class TestCotas(RotasBase):
    def setUp(self) -> None:
        super().setUp()
        for limitador in (main.limitador, main.limitadorApp):
            limitador.batidas.clear()
            self.addCleanup(limitador.batidas.clear)
        self.comBanco(lambda *_: [])

    def pedir(self, rota, vezes, cabecalhos=None):
        return [self.cliente.get(rota, headers=cabecalhos).status_code for _ in range(vezes)]

    def testPaineisDaMesmaRedeNaoCalamOApp(self):
        publicas = self.pedir("/v1/publico/trajeto", 121)
        self.assertEqual((publicas.count(200), publicas[-1]), (120, 429))
        self.assertEqual(self.pedir("/v1/estado", 1, COM_TOKEN), [200])

    def testOAppTambemTemTeto(self):
        self.assertEqual(self.pedir("/v1/estado", 121, COM_TOKEN)[-1], 429)

    def testAdivinharTokenGastaACotaPublica(self):
        errado = {"Authorization": "Bearer chute"}
        self.assertEqual(self.pedir("/v1/estado", 121, errado)[-2:], [401, 429])


class TestErrosComCodigoCerto(RotasBase):
    def falhar(self, erro):
        def consultar(*_):
            raise erro

        self.comBanco(consultar)

    def testBancoForaE503(self):
        self.falhar(psycopg.OperationalError("couldn't get a connection"))
        r = self.cliente.get("/v1/estado", headers=COM_TOKEN)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("connection", r.text, "o motivo fica no log, não na resposta")
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")

    def testValorQueOBancoRecusaE400(self):
        self.falhar(psycopg.DataError("NUL"))
        r = self.cliente.get("/v1/eventos?tipo=%00", headers=COM_TOKEN)
        self.assertEqual(r.status_code, 400)

    def testTokenComAcentoE401(self):
        r = self.cliente.get("/v1/estado", headers={"Authorization": b"Bearer \xe9"})
        self.assertEqual(r.status_code, 401)

    def testDataSemFusoValeComoUtc(self):
        self.comBanco(lambda *_: [])
        r = self.cliente.get("/v1/trajeto?desde=2026-12-01T00:00:00", headers=COM_TOKEN)
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
