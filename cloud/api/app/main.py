"""API de leitura da telemetria do robô.

O que faltava para fechar o círculo. A telemetria já ia do robô até o
TimescaleDB — mas o app não tinha como voltar a lê-la: um celular não fala
Postgres, e abrir o banco para a internet para que ele falasse seria trocar um
buraco por um bem maior. Esta API é a peça do meio, e é **só de leitura**:
quem grava continua sendo o `ingestor`.

    robô ──MQTT──► bridge ──► broker remoto ──► ingestor ──► TimescaleDB
                                                                 │
                                              app ◄── esta API ◄─┘
                                     landing page ◄──┘

Duas portas, com propósitos diferentes: `/v1/...` exige token e serve tudo;
`/v1/publico/...` não exige nada e serve menos (ver `seguranca.py`).

Configuração por variáveis de ambiente:
    API_TOKEN               o que o app manda em `Authorization: Bearer`
    CORS_ORIGENS            origens da landing page, separadas por vírgula
    PUBLICO_HABILITADO      (default true) liga as rotas sem token
    PRECISAO_GPS_PUBLICA    (default 4) casas decimais nas rotas sem token
    PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE
"""

from __future__ import annotations

import logging
import math
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import consultas, seguranca
from .banco import Banco

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("api")

banco = Banco()

#: Teto por IP. Generoso para o app (que atualiza a cada poucos segundos) e
#: apertado o bastante para uma aba esquecida não derrubar a VM.
limitador = seguranca.Limitador(teto=120, janelaS=60.0)

#: Cota à parte para quem tem token. Na rede do campus todos saem pelo mesmo IP,
#: e com uma cota só vinte painéis públicos abertos calavam o app.
limitadorApp = seguranca.Limitador(teto=120, janelaS=60.0)

#: A resposta do resumo público, guardada por alguns segundos. Ver
#: `resumo_publico` e `seguranca.CACHE_RESUMO_S`.
cacheResumo = seguranca.CacheCurto(seguranca.CACHE_RESUMO_S)


@asynccontextmanager
async def cicloDeVida(_: FastAPI):
    banco.abrir()
    if not seguranca.tokenConfigurado():
        # Aviso gritado no arranque: sem token, as rotas do app recusam todo
        # mundo, e o sintoma (401 em tudo) não diz onde está o problema.
        logger.error("API_TOKEN vazio: as rotas do app vão recusar todas as requisições")
    yield
    banco.fechar()


app = FastAPI(
    title="Atlas — telemetria",
    description="Leitura do histórico do robô Atlas (Engenharia de Computação, Setrem).",
    version="1.0.0",
    lifespan=cicloDeVida,
    # As páginas /docs e /redoc puxam script de outro site, e a CSP abaixo o
    # bloqueia: só abririam em branco. A descrição segue em /openapi.json.
    docs_url=None,
    redoc_url=None,
)


#: Cabeçalhos de segurança em toda resposta. São baratos e cobrem o caso em que
#: alguém aponta um navegador — ou uma página de terceiros — para esta API, que
#: hoje serve só JSON mas responde a qualquer origem que a alcance pelo túnel.
#:
#: - **nosniff**: o navegador não tenta adivinhar que o JSON é HTML e executá-lo.
#: - **frame-ancestors / X-Frame-Options**: a resposta não pode ser embutida num
#:   iframe de outro site (clickjacking não se aplica a JSON, mas custa uma linha).
#: - **CSP `default-src 'none'`**: uma resposta desta API não carrega script,
#:   imagem nem estilo de lugar nenhum — não há o que carregar, e dizer isso
#:   fecha a porta a um XSS refletido caso uma rota um dia devolva HTML por engano.
#: - **HSTS**: o navegador passa a exigir HTTPS neste host pelos próximos dois
#:   anos. Só afeta quem chega pelo domínio da Cloudflare (o único caminho até
#:   aqui), e nunca `includeSubDomains`, para não impor a regra ao resto do
#:   domínio pessoal de quem hospeda.
_CABECALHOS_SEGURANCA = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Strict-Transport-Security": "max-age=63072000",
}


@app.middleware("http")
async def cabecalhosDeSeguranca(request: Request, callNext):
    resposta = await callNext(request)
    for chave, valor in _CABECALHOS_SEGURANCA.items():
        resposta.headers.setdefault(chave, valor)
    return resposta


@app.exception_handler(psycopg.OperationalError)
def bancoIndisponivel(_: Request, exc: psycopg.OperationalError) -> JSONResponse:
    """Banco fora, pool esgotado ou consulta cortada pelo teto de tempo."""
    logger.warning("consulta falhou: %s", exc)
    return JSONResponse({"detail": "banco indisponível; tente em instantes"}, status_code=503)


@app.exception_handler(psycopg.DataError)
def pedidoInvalido(_: Request, exc: psycopg.DataError) -> JSONResponse:
    """O banco recusou um valor que veio na URL (um NUL no meio, por exemplo)."""
    logger.warning("valor recusado pelo banco: %s", exc)
    return JSONResponse({"detail": "parâmetro inválido"}, status_code=400)


origens = [o.strip() for o in os.environ.get("CORS_ORIGENS", "").split(",") if o.strip()]
if origens:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origens,
        # Só leitura: nenhuma rota daqui muda nada, então nem GET precisa de
        # credencial de navegador. Manter fechado evita que uma página de
        # terceiros use o cookie de alguém para falar com a API.
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Authorization"],
    )


# ---------------------------------------------------------------------------
# Porteiros
# ---------------------------------------------------------------------------
def cliente(request: Request) -> str:
    """Quem está pedindo, para o limitador.

    Atrás do túnel da Cloudflare o IP da conexão é sempre o do `cloudflared`,
    e limitar por ele limitaria todo mundo junto. `CF-Connecting-IP` é o
    cabeçalho que a Cloudflare põe com o IP real — e só dá para confiar nele
    porque nada além do túnel alcança esta API. Ver `CONFIAR_EM_PROXY`, que é
    onde essa suposição vira uma chave que dá para desligar.
    """
    if seguranca.CONFIAR_EM_PROXY:
        real = request.headers.get("CF-Connecting-IP") or request.headers.get(
            "X-Forwarded-For", ""
        )
        if real:
            return real.split(",")[0].strip()
    return request.client.host if request.client else "desconhecido"


async def exigeToken(
    request: Request, authorization: str | None = Header(default=None)
) -> None:
    valido = seguranca.tokenConfere(authorization)
    # Token errado gasta a cota pública: tentar adivinhar não ganha cota extra.
    cota = limitadorApp if valido else limitador
    if not cota.permitir(cliente(request)):
        raise HTTPException(status_code=429, detail="requisições demais; tente em um minuto")
    if not valido:
        raise HTTPException(status_code=401, detail="token ausente ou inválido")


async def portaPublica(request: Request) -> None:
    if not seguranca.PUBLICO_HABILITADO:
        raise HTTPException(status_code=404, detail="rotas públicas desligadas")
    if not limitador.permitir(cliente(request)):
        raise HTTPException(status_code=429, detail="requisições demais; tente em um minuto")


# ---------------------------------------------------------------------------
# As rotas abaixo são `def`, e não `async def`: o psycopg daqui é bloqueante, e
# numa rota `async` uma consulta lenta para a API inteira, inclusive `/saude`. Com
# `def` o FastAPI roda cada uma numa thread. Os porteiros acima continuam `async`:
# rodam todos no mesmo laço, e é isso que dispensa cadeado no limitador.
# ---------------------------------------------------------------------------
# Saúde
# ---------------------------------------------------------------------------
@app.get("/saude", tags=["saúde"])
def saude() -> JSONResponse:
    """Sem token de propósito: é o healthcheck do Docker e do túnel.

    Não conta nada sobre o robô — só se esta API consegue falar com o banco.
    """
    dePe, erro = banco.estaDePe()
    corpo: dict[str, Any] = {
        "ok": dePe,
        "banco": dePe,
        "token_configurado": seguranca.tokenConfigurado(),
        "publico": seguranca.PUBLICO_HABILITADO,
    }
    if erro:
        corpo["erro"] = erro
    return JSONResponse(corpo, status_code=200 if dePe else 503)


# ---------------------------------------------------------------------------
# Rotas do app
# ---------------------------------------------------------------------------
@app.get("/v1/estado", tags=["app"], dependencies=[Depends(exigeToken)])
def estado() -> dict:
    """O último valor de cada tipo de telemetria — o painel do app.

    Vem com `idade_s` já calculado. Sem ele, a tela mostraria "bateria 83%" com
    a mesma cara para um dado de agora e para um de anteontem, que é
    exatamente o erro que faz alguém confiar num robô desligado.
    """
    linhas = banco.consultar(*consultas.estadoAtual())
    agora = consultas.agora()
    itens = {
        tipo: {
            "ts": iso(ts),
            "idade_s": round((agora - ts).total_seconds(), 1),
            "dados": payload,
        }
        for tipo, ts, payload in linhas
    }
    return {"gerado_em": iso(agora), "itens": itens}


@app.get("/v1/trajeto", tags=["app"], dependencies=[Depends(exigeToken)])
def trajeto(
    desde: datetime | None = None,
    ate: datetime | None = None,
    limite: int | None = Query(default=None, ge=1),
) -> dict:
    """Os pontos do percurso, para desenhar a linha no mapa."""
    linhas = banco.consultar(*consultas.trajeto(desde, ate, limite))
    pontos = [montarPonto(ts, payload) for ts, payload in linhas]
    return {"pontos": pontos, "total": len(pontos)}


@app.get("/v1/serie/{tipo}", tags=["app"], dependencies=[Depends(exigeToken)])
def serie(
    tipo: str,
    campo: str = Query(
        description="campo numérico do payload; aninhado com pontos, ex.: percentual, cpu.uso_pct",
    ),
    intervalo: str = Query(default="1h"),
    desde: datetime | None = None,
    ate: datetime | None = None,
) -> dict:
    """Média de um campo ao longo do tempo — o gráfico do app."""
    if intervalo not in consultas.INTERVALOS:
        opcoes = ", ".join(consultas.INTERVALOS)
        raise HTTPException(status_code=400, detail=f"intervalo inválido (use: {opcoes})")
    if not consultas.campoValido(campo):
        raise HTTPException(status_code=400, detail="nome de campo inválido")

    linhas = banco.consultar(*consultas.serie(tipo, campo, desde, ate, intervalo))
    return {
        "tipo": tipo,
        "campo": campo,
        "intervalo": intervalo,
        "pontos": [
            {"ts": iso(instante), "valor": valor, "amostras": amostras}
            for instante, valor, amostras in linhas
            if valor is not None
        ],
    }


@app.get("/v1/eventos", tags=["app"], dependencies=[Depends(exigeToken)])
def eventos(
    tipo: str | None = None,
    limite: int | None = Query(default=None, ge=1),
    # O nome na URL é contrato com o app e o site; sem o `alias` ele viraria
    # `antesDe`, e o FastAPI ignora calado o parâmetro que não conhece.
    antesDe: datetime | None = Query(
        default=None, alias="antes_de", description="paginação: ts da última linha"
    ),
) -> dict:
    """As mensagens como chegaram. Feio, e é o que salva uma depuração em campo."""
    linhas = banco.consultar(*consultas.eventos(tipo, limite, antesDe))
    registros = [
        {"ts": iso(ts), "tipo": t, "topico": topico, "dados": payload}
        for ts, t, topico, payload in linhas
    ]
    return {
        "eventos": registros,
        # A próxima página começa antes da última linha desta. Vazio quando
        # acabou — é assim que a tela sabe parar de pedir.
        "proximo_antes_de": registros[-1]["ts"] if len(registros) >= 1 else None,
    }


# ---------------------------------------------------------------------------
# Rotas da landing page (sem token, e servindo menos)
# ---------------------------------------------------------------------------
@app.get("/v1/publico/resumo", tags=["público"], dependencies=[Depends(portaPublica)])
def resumoPublico() -> dict:
    """Quantas mensagens de cada tipo, e quando foi a última.

    Mostra que o robô existe e está vivo sem contar onde ele está.

    A resposta fica guardada por um minuto (`CACHE_RESUMO_S`): esta é a
    consulta mais cara da API — conta a tabela inteira, sem recorte de tempo —
    e é a única cara que se serve **sem token**. Sem o cache, o custo cresceria
    com o histórico e com o número de pessoas com a página aberta ao mesmo
    tempo; com ele, é uma consulta por minuto e pronto.
    """
    return cacheResumo.buscar(montarResumo)


def montarResumo() -> dict:
    linhas = banco.consultar(*consultas.resumo())
    agora = consultas.agora()
    return {
        "gerado_em": iso(agora),
        "tipos": [
            {
                "tipo": tipo,
                "total": total,
                "ultima": iso(ultima),
                "idade_s": round((agora - ultima).total_seconds(), 1) if ultima else None,
                "demo": demo is True,
            }
            for tipo, total, ultima, demo in linhas
        ],
    }


@app.get("/v1/publico/trajeto", tags=["público"], dependencies=[Depends(portaPublica)])
def trajetoPublico(limite: int | None = Query(default=200, ge=1, le=500)) -> dict:
    """O percurso recente, com a precisão reduzida.

    ~11 metros de resolução: dá para ver o robô andando pelo campus, e não dá
    para saber em que sala ele está. Ver `PRECISAO_GPS_PUBLICA`.
    """
    linhas = banco.consultar(*consultas.trajeto(None, None, limite))
    pontos = []
    for ts, payload in linhas:
        ponto = montarPonto(ts, payload)
        ponto["lat"] = seguranca.arredondarCoordenada(ponto["lat"])
        ponto["lon"] = seguranca.arredondarCoordenada(ponto["lon"])
        # Contagem de satélites e velocidade não dizem onde o robô está, mas
        # também não interessam a quem só está vendo a página: fora.
        ponto.pop("satelites", None)
        pontos.append(ponto)
    return {"pontos": pontos, "total": len(pontos), "precisao_casas": seguranca.PRECISAO_GPS_PUBLICA}


@app.get("/v1/publico/saude", tags=["público"], dependencies=[Depends(portaPublica)])
def saudePublica() -> dict:
    """A saúde do Pi mais recente — temperatura, CPU, memória, disco, rede.

    Servida sem token porque nada aqui diz onde o robô está nem é segredo (ao
    contrário do trajeto). Vem com `idade_s` calculado: sem ele a tela mostraria
    "45 °C" com a mesma cara para um dado de agora e para um de ontem — o mesmo
    cuidado de `/v1/estado`. Sem nenhuma leitura ainda, `dados` é `null`.
    """
    linhas = banco.consultar(*consultas.saudeSistema())
    agora = consultas.agora()
    if not linhas:
        return {"gerado_em": iso(agora), "ts": None, "idade_s": None, "dados": None}
    ts, payload = linhas[0]
    return {
        "gerado_em": iso(agora),
        "ts": iso(ts),
        "idade_s": round((agora - ts).total_seconds(), 1),
        "dados": payload,
    }


# ---------------------------------------------------------------------------
def iso(momento: datetime | None) -> str | None:
    """Instante em ISO 8601 com fuso — o formato que `DateTime.parse` do Dart lê."""
    return momento.isoformat() if momento else None


def montarPonto(ts: datetime, payload: dict) -> dict:
    """Uma leitura de GPS no formato que o mapa espera."""
    return {
        "ts": iso(ts),
        "lat": numero(payload.get("lat")),
        "lon": numero(payload.get("lon")),
        "velocidade_kmh": numero(payload.get("velocidade_kmh")),
        "satelites": payload.get("satelites"),
        # Dado gerado por `cloud/scripts/`, e não pelo robô: a tela precisa dizer.
        "demo": payload.get("demo") is True,
    }


def numero(valor: Any) -> float | None:
    """Converte com tolerância: o payload é JSON livre e pode trazer texto."""
    try:
        convertido = float(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    return convertido if math.isfinite(convertido) else None
