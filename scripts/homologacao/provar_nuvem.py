"""Prova o caminho dos dados e a API, da máquina que hospeda os contêineres.

    Pi (serviços e RobotEye) -> mosquitto do Pi -> bridge -> broker da nuvem
        -> ingestor -> TimescaleDB -> API -> Caddy -> app e site

Os pedidos entram pelo Caddy, na mesma porta que o túnel usaria.
"""

import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.request

from resultado import Resultado

BASE = f"http://127.0.0.1:{os.environ['CADDY_PORT']}"
COMPOSE = os.environ["HOMOLOG_COMPOSE"].split()
TOKEN = os.environ["API_TOKEN"]
NUVEM, CORPO, CARA = "nuvem", "corpo+nuvem", "RobotEye+nuvem"
r = Resultado()


def compose(*args: str, entrada: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([*COMPOSE, *args], input=entrada, capture_output=True, timeout=90)


def exigir(*args: str, entrada: bytes | None = None) -> bytes:
    feito = compose(*args, entrada=entrada)
    if feito.returncode:
        raise RuntimeError(f"{args}: {feito.stderr.decode(errors='replace')[-300:]}")
    return feito.stdout


def pedir(caminho: str, token: str | None = TOKEN) -> tuple[int, str]:
    pedido = urllib.request.Request(BASE + caminho)
    if token:
        pedido.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(pedido, timeout=15) as resposta:
            return resposta.status, resposta.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")
    except OSError as exc:
        return 0, str(exc)


def lerJson(caminho: str) -> dict:
    codigo, corpo = pedir(caminho)
    if codigo != 200:
        raise RuntimeError(f"{caminho} respondeu {codigo}: {corpo[:200]}")
    return json.loads(corpo)


def eventos(tipo: str, limite: int = 50, **filtros: str) -> list[dict]:
    extra = "".join(f"&{k}={urllib.request.quote(v)}" for k, v in filtros.items())
    return lerJson(f"/api/v1/eventos?tipo={tipo}&limite={limite}{extra}")["eventos"]


def publicar(tipo: str, *linhas: bytes) -> None:
    """Publica no broker do Pi, uma mensagem por linha."""
    exigir("exec", "-T", "pi", "mosquitto_pub", "-q", "1", "-l", "-t", f"robo/telemetria/{tipo}",
           entrada=b"\n".join(linhas) + b"\n")


def esperar(condicao, limite: float) -> bool:
    fim = time.time() + limite
    while time.time() < fim:
        try:
            if condicao():
                return True
        except RuntimeError:
            pass  # a API ainda está voltando
        time.sleep(0.5)
    return False


def marcas(tipo: str) -> list:
    return [e["dados"].get("marca") for e in eventos(tipo, 200)]


def provarEntrada() -> None:
    codigo, corpo = pedir("/api/saude", None)
    r.anotar(NUVEM, codigo == 200, "API e banco no ar pelo Caddy", "" if codigo == 200 else corpo[:150])
    rotas = ["/v1/estado", "/v1/trajeto", "/v1/eventos", "/v1/serie/sistema?campo=temperatura_c"]
    abertas = [f"{rota}={pedir('/api' + rota, t)[0]}" for rota in rotas for t in (None, "token-errado")
               if pedir("/api" + rota, t)[0] != 401]
    r.anotar(NUVEM, not abertas, "rotas do app recusam quem não tem o token", ", ".join(abertas))
    erradas = [f"{rota}={pedir('/api' + rota)[0]}" for rota in rotas if pedir("/api" + rota)[0] != 200]
    r.anotar(NUVEM, not erradas, "rotas do app respondem com o token", ", ".join(erradas))
    anonimo = compose("exec", "-T", "pi", "mosquitto_pub", "-h", "mosquitto", "-t", "robo/x", "-m", "x")
    r.anotar(NUVEM, anonimo.returncode != 0, "broker da nuvem recusa conexão sem senha")


def provarSite() -> None:
    ruins = [p for p in ("/", "/painel/", "/completo/", "/aoVivo.js", "/completo/completo.js", "/estilo.css")
             if pedir(p, None)[0] != 200]
    r.anotar(NUVEM, not ruins, "páginas do site servidas pelo Caddy", ", ".join(ruins))
    r.anotar(NUVEM, pedir("/README.md", None)[0] == 404, "arquivos .md não são servidos")


def provarTelemetriaDoCorpo() -> None:
    chegou = esperar(lambda: lerJson("/api/v1/estado")["itens"]["sistema"]["idade_s"] < 15
                     if "sistema" in lerJson("/api/v1/estado")["itens"] else False, 45)
    r.anotar(CORPO, chegou, "saúde do Pi chega à API")
    andou = [e for e in eventos("motores", 200) if e["dados"].get("esquerda") or e["dados"].get("direita")]
    r.anotar(CORPO, bool(andou), "movimento das provas do corpo aparece no histórico")


def provarConversa() -> None:
    segredo = "segredo" + secrets.token_hex(6)
    exigir("exec", "-T", "pi", "/opt/ponte/bin/python", "/homologacao/provar_conversa.py", segredo)
    chegou = esperar(lambda: eventos("escuta") and eventos("ia"), 20)
    r.anotar(CARA, chegou, "medidas da escuta e da IA chegam à API")
    vazou = any(segredo in pedir(f"/api/v1/eventos?tipo={t}&limite=50")[1] for t in ("escuta", "ia"))
    r.anotar(CARA, chegou and not vazou, "o texto da conversa não chega à nuvem")


def provarMensagensRuins() -> None:
    marca = secrets.token_hex(4)
    publicar("homologacao", b"nao e json", b"[1, 2]", b'{"x": NaN}', b"\xff\xfe", b'{"x": "\\u0000"}',
             b"[" * 5000, b'{"ts": ' + b"9" * 400 + b"}")
    boa = json.dumps({"ts": time.time(), "marca": marca}).encode()
    publicar("homologacao", boa)
    chegou = esperar(lambda: marca in marcas("homologacao"), 20)
    quedas = subprocess.run(
        ["docker", "inspect", "-f", "{{.RestartCount}}", exigir("ps", "-q", "ingestor").decode().strip()],
        capture_output=True, text=True).stdout.strip()
    r.anotar(NUVEM, chegou and quedas == "0", "mensagem malformada não derruba o ingestor",
             "" if quedas == "0" else f"o ingestor caiu {quedas} vezes")


def provarRelogioErrado() -> None:
    publicar("relogio", json.dumps({"ts": time.time() + 365 * 86400, "marca": "futuro"}).encode())
    esperar(lambda: "futuro" in marcas("relogio"), 15)
    publicar("relogio", json.dumps({"ts": time.time(), "marca": "agora"}).encode())
    esperar(lambda: "agora" in marcas("relogio"), 15)
    ultimo = lerJson("/api/v1/estado")["itens"].get("relogio", {}).get("dados", {}).get("marca")
    r.anotar(NUVEM, ultimo == "agora", "leitura com hora adiantada não esconde a de agora", f"última: {ultimo}")


def provarPaginacao() -> None:
    primeira = eventos("sistema", 3)
    segunda = eventos("sistema", 3, antes_de=primeira[-1]["ts"]) if primeira else []
    passou = bool(segunda) and segunda[0]["ts"] < primeira[-1]["ts"]
    r.anotar(NUVEM, passou, "a segunda página do histórico é mais antiga que a primeira")


def provarGpsPublico() -> None:
    publicar("gps", json.dumps({"ts": time.time(), "fix": True, "lat": -27.77081234, "lon": -54.24061234}).encode())
    esperar(lambda: lerJson("/api/v1/trajeto")["pontos"], 15)
    exato = lerJson("/api/v1/trajeto")["pontos"]
    publico = json.loads(pedir("/api/v1/publico/trajeto", None)[1]).get("pontos", [])
    passou = bool(exato and publico) and exato[-1]["lat"] == -27.77081234 and publico[-1]["lat"] == -27.7708
    r.anotar(NUVEM, passou, "posição pública sai arredondada, a do app sai exata")


def provarBancoSoLeitura() -> None:
    # A imagem confia em quem conecta por dentro; a senha não está em prova aqui.
    escrita = compose("exec", "-T", "timescaledb", "psql", "-U", os.environ["API_PGUSER"], "-d", "robo",
                      "-c", "DELETE FROM telemetria")
    r.anotar(NUVEM, b"permission denied" in escrita.stderr, "usuário da API não consegue apagar histórico")


def provarQuedaDaNuvem() -> None:
    lote = secrets.token_hex(4)
    esperadas = {f"{lote}-{i}" for i in range(20)}
    exigir("stop", "ingestor", "mosquitto")
    publicar("queda", *(json.dumps({"ts": time.time(), "marca": m}).encode() for m in sorted(esperadas)))
    desde = str(int(time.time()))
    exigir("start", "mosquitto")
    # A ordem que perde dado, forçada em vez de sorteada: a bridge volta (em até
    # 30 s) e entrega a fila antes de o ingestor estar ouvindo.
    if not esperar(lambda: b"New bridge connected" in exigir("logs", "--since", desde, "mosquitto"), 45):
        raise RuntimeError("a bridge do Pi não voltou em 45 s")
    time.sleep(2)
    exigir("start", "ingestor")
    esperar(lambda: esperadas <= set(marcas("queda")), 30)
    chegaram = len(esperadas & set(marcas("queda")))
    r.anotar(CORPO, chegaram == 20, "telemetria feita sem a nuvem sobe quando ela volta", f"{chegaram} de 20")


def provarQuedaDoBanco() -> None:
    marca = secrets.token_hex(4)
    exigir("restart", "timescaledb")
    voltou = esperar(lambda: pedir("/api/saude", None)[0] == 200, 60)
    publicar("queda", json.dumps({"ts": time.time(), "marca": marca}).encode())
    chegou = esperar(lambda: marca in marcas("queda"), 30)
    r.anotar(NUVEM, voltou and chegou, "banco reiniciado: API e ingestor voltam sozinhos")


for prova in (provarEntrada, provarSite, provarTelemetriaDoCorpo, provarConversa, provarMensagensRuins,
              provarRelogioErrado, provarPaginacao, provarGpsPublico, provarBancoSoLeitura,
              provarQuedaDaNuvem, provarQuedaDoBanco):
    try:
        prova()
    except Exception as exc:
        r.anotar(NUVEM, False, prova.__name__, f"erro na prova: {exc!r}"[:400])
r.sair()
