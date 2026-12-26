"""Prova o caminho dos dados e a API, da máquina que hospeda os contêineres.

    Pi (serviços e RobotEye) -> mosquitto do Pi -> bridge -> broker da nuvem
        -> ingestor -> TimescaleDB -> API -> Caddy -> app e site

Os pedidos entram pelo Caddy, na mesma porta que o túnel usaria.
"""

import json
import os
import re
import secrets
import subprocess
import time
import urllib.error
import urllib.request

from resultado import Resultado

BASE = f"http://127.0.0.1:{os.environ['CADDY_PORT']}"
COMPOSE = os.environ["HOMOLOG_COMPOSE"].split()
TOKEN = os.environ["API_TOKEN"]
SENHA = ("-u", os.environ["MQTT_USERNAME"], "-P", os.environ["MQTT_PASSWORD"])
FILA = 5000  # bem acima das 1000 que o mosquitto guarda por padrão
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


def sql(consulta: str) -> list[int]:
    """Uma linha de números, direto do banco."""
    saida = exigir("exec", "-T", "timescaledb", "psql", "-U", os.environ["PGUSER"], "-d",
                   os.environ["PGDATABASE"], "-AtF", ",", "-c", consulta)
    return [int(n) for n in saida.decode().strip().split(",")]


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


def esperarEscoar(contar, total: int, parada: float = 30, teto: float = 600) -> int:
    """Espera a fila enquanto ela anda; para se nada novo chegar em `parada` s.

    Perder mensagem e gravar devagar são defeitos diferentes: um prazo curto e
    fixo os confundiria.
    """
    inicio = mudou = time.time()
    antes = contar()
    while antes < total and time.time() - mudou < parada and time.time() - inicio < teto:
        time.sleep(0.5)
        agora = contar()
        if agora != antes:
            antes, mudou = agora, time.time()
    return antes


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
    mandar = ("exec", "-T", "pi", "mosquitto_pub", "-h", "mosquitto", "-t", "robo/x", "-m", "x")
    comSenha = compose(*mandar, *SENHA)
    anonimo = compose(*mandar)
    # Recusa é o broker dizer que não autoriza; fora do ar ou nome errado não conta.
    recusou = anonimo.returncode and re.search(rb"not authori[sz]ed", anonimo.stderr, re.I)
    r.anotar(NUVEM, not comSenha.returncode and bool(recusou), "broker da nuvem recusa conexão sem senha",
             "" if recusou else (anonimo.stderr or b"aceitou").decode(errors="replace").strip()[:150])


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
    # No banco, e não pela API: um erro dela não pode passar por "não vazou".
    linhas = sql(f"SELECT count(*), count(*) FILTER (WHERE payload::text LIKE '%{segredo}%') FROM telemetria")
    r.anotar(CARA, chegou and linhas[0] > 0 and linhas[1] == 0, "o texto da conversa não chega à nuvem",
             f"em {linhas[1]} de {linhas[0]} registros")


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
    chegou = esperar(lambda: "futuro" in marcas("relogio"), 15)
    publicar("relogio", json.dumps({"ts": time.time(), "marca": "agora"}).encode())
    esperar(lambda: "agora" in marcas("relogio"), 15)
    ultimo = lerJson("/api/v1/estado")["itens"].get("relogio", {}).get("dados", {}).get("marca")
    r.anotar(NUVEM, chegou and ultimo == "agora", "leitura com hora adiantada não esconde a de agora",
             f"última: {ultimo}" if chegou else "a adiantada nem chegou: nada foi provado")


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


def esperarFilaDaBridge() -> None:
    """Volta quando tudo o que o Pi guardou já está no broker da nuvem.

    A bridge entrega em ordem: a marca publicada agora só passa depois da fila.
    """
    topico = "robo/telemetria/fimdafila"
    ouvinte = subprocess.Popen(
        [*COMPOSE, "exec", "-T", "pi", "mosquitto_sub", "-h", "mosquitto", *SENHA, "-t", topico, "-C", "1",
         "-W", "60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while ouvinte.poll() is None:  # repetida, porque o ouvinte leva um instante para assinar
        publicar("fimdafila", b"{}")
        time.sleep(1)
    if ouvinte.returncode:
        raise RuntimeError("a bridge não terminou de entregar a fila em 60 s")


def provarQuedaDaNuvem() -> None:
    lote = secrets.token_hex(4)
    # Sem o ingestor desde antes: ele tem de achar a fila inteira ao voltar, que
    # é a ordem que perde dado, forçada em vez de sorteada.
    exigir("stop", "ingestor", "mosquitto")
    publicar("queda", *(json.dumps({"ts": time.time(), "marca": f"{lote}-{i}"}).encode() for i in range(FILA)))
    desde = str(int(time.time()))
    exigir("start", "mosquitto")
    if not esperar(lambda: b"New bridge connected" in exigir("logs", "--since", desde, "mosquitto"), 45):
        raise RuntimeError("a bridge do Pi não voltou em 45 s")
    esperarFilaDaBridge()
    exigir("start", "ingestor")
    inicio = time.time()

    def gravadas() -> list[int]:
        return sql("SELECT count(*), count(DISTINCT payload->>'marca') FROM telemetria "
                   f"WHERE tipo = 'queda' AND payload->>'marca' LIKE '{lote}-%'")

    esperarEscoar(lambda: gravadas()[1], FILA)
    levou = time.time() - inicio
    linhas, distintas = gravadas()
    r.anotar(CORPO, distintas == FILA, "telemetria feita sem a nuvem sobe quando ela volta",
             f"{distintas} de {FILA} em {levou:.0f} s, {distintas / levou:.0f} por segundo; "
             f"{linhas - distintas} repetidas")


def provarQuedaDoBanco() -> None:
    marca = secrets.token_hex(4)
    exigir("restart", "timescaledb")
    voltou = esperar(lambda: pedir("/api/saude", None)[0] == 200, 60)
    publicar("queda", json.dumps({"ts": time.time(), "marca": marca}).encode())
    chegou = esperar(lambda: marca in marcas("queda"), 30)
    r.anotar(NUVEM, voltou and chegou, "banco reiniciado: API e ingestor voltam sozinhos",
             f"API {'voltou' if voltou else 'não voltou'}; mensagem nova {'gravada' if chegou else 'não gravada em 30 s'}")


def main() -> None:
    for prova in (provarEntrada, provarSite, provarTelemetriaDoCorpo, provarConversa, provarMensagensRuins,
                  provarRelogioErrado, provarPaginacao, provarGpsPublico, provarBancoSoLeitura,
                  provarQuedaDaNuvem, provarQuedaDoBanco):
        try:
            prova()
        except Exception as exc:
            r.anotar(NUVEM, False, prova.__name__, f"erro na prova: {exc!r}"[:400])
    r.sair()


if __name__ == "__main__":
    main()
