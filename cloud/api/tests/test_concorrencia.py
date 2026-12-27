"""Uma consulta lenta não pode parar a API inteira (AT-03).

O psycopg daqui é bloqueante. Numa rota `async def` ele prende o laço de
eventos, e até o `/saude` espera a consulta do vizinho terminar.
"""

from __future__ import annotations

import asyncio
import threading
import unittest
from unittest import mock

import httpx2 as httpx

from app import main


class TestConsultaLentaNaoTravaAApi(unittest.TestCase):
    def testSaudeRespondeComUmaConsultaPresa(self):
        soltar = threading.Event()
        presa = threading.Event()

        def consultaLenta(*_):
            presa.set()
            soltar.wait(3)
            return []

        async def cenario() -> bool:
            transporte = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(transport=transporte, base_url="http://api") as cliente:
                lenta = asyncio.create_task(cliente.get("/v1/publico/trajeto"))
                while not presa.is_set():
                    await asyncio.sleep(0.01)
                resposta = await cliente.get("/saude")
                aindaPresa = not lenta.done()
                soltar.set()
                await lenta
                return resposta.status_code == 200 and aindaPresa

        with (
            mock.patch.object(main.banco, "consultar", consultaLenta),
            mock.patch.object(main.banco, "estaDePe", return_value=(True, "")),
        ):
            self.assertTrue(asyncio.run(cenario()), "o /saude esperou a consulta lenta")


if __name__ == "__main__":
    unittest.main()
