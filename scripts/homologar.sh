#!/usr/bin/env bash
#
# Homologa corpo, nuvem e cara juntos, em contêineres, sem robô.
#
#   ./scripts/homologar.sh                                as branches equipe/*
#   ./scripts/homologar.sh --corpo main --nuvem main --cara main
#   ./scripts/homologar.sh --manter                       deixa o ambiente no ar, sem a trava
#
# Testa o que está COMMITADO nas referências pedidas. Corpo e nuvem moram no
# mesmo repositório: a junção é feita em memória, sem criar branch nem commit, e
# conflito entre eles reprova. RobotEye: $ROBOTEYE, ../cara ou ../RobotEye.
#
# Sai com 0 só se tudo passou. Passar aqui não substitui o robô: a lista do que
# fica sem prova sai no fim.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CORPO=equipe/corpo NUVEM=equipe/nuvem CARA=equipe/cara MANTER=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --corpo) CORPO="${2:?}"; shift 2 ;;
        --nuvem) NUVEM="${2:?}"; shift 2 ;;
        --cara)  CARA="${2:?}"; shift 2 ;;
        --manter) MANTER=true; shift ;;
        -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
        *) echo "opção desconhecida: $1 (use --help)" >&2; exit 1 ;;
    esac
done
if [[ -z "${ROBOTEYE:-}" ]]; then
    for pasta in "$RAIZ/../cara" "$RAIZ/../RobotEye"; do
        [[ -e "$pasta/.git" ]] && ROBOTEYE="$pasta" && break
    done
fi
: "${ROBOTEYE:?não achei o RobotEye; aponte com ROBOTEYE=/caminho}"

RODADA="" LOGS=""
descendentes() {
    local filho
    for filho in $(pgrep -P "$1" || true); do echo "$filho"; descendentes "$filho"; done
}
# Para tudo o que ainda roda. Vem antes de apagar as fontes, que os contêineres
# das suítes leem. O testar.sh remove os dele ao receber o TERM.
parar() {
    local pids; pids="$(descendentes $$)"
    # shellcheck disable=SC2086
    kill -TERM $pids 2>/dev/null || true
    # Sem rodada nossa, um contêiner com esse nome é de outra homologação.
    if [[ -n "$RODADA" ]]; then
        docker rm -f atlas-homolog-suite-cara atlas-homolog-senha >/dev/null 2>&1 || true
    fi
    local vivo limite=$((SECONDS + 20))
    while vivo="$(jobs -pr)" && [[ -n "$vivo" ]] && ((SECONDS < limite)); do sleep 0.2; done
    # shellcheck disable=SC2086
    if [[ -n "$vivo" ]]; then kill -KILL $pids 2>/dev/null || true; fi
}
encerrar() {
    local codigo=$?
    trap - EXIT
    trap '' INT TERM   # um segundo Ctrl+C não deixa a limpeza pela metade
    parar
    if [[ -z "$RODADA" ]]; then exit "$codigo"; fi
    if [[ -f "$RODADA/orquestrador/cloud/.env" ]]; then
        "${COMPOSE[@]}" logs --no-color >"$LOGS/nuvem.log" 2>&1 || true
        "${COMPOSE[@]}" cp pi:/var/log/homologacao "$LOGS/pi" >/dev/null 2>&1 || true
        # Interrompida no meio não vira ambiente para depurar.
        if $MANTER && [[ $codigo -ne 130 ]]; then
            echo "Ambiente no ar: http://127.0.0.1:$CADDY_PORT  (token no .env de $RODADA/orquestrador/cloud)"
            echo "Para derrubar: docker compose -p atlas-homolog down -v"
        else
            MANTER=false
            "${COMPOSE[@]}" down -v --remove-orphans >"$LOGS/derrubar.log" 2>&1 \
                || echo "    [AVISO ] não consegui derrubar tudo; ver $LOGS/derrubar.log"
        fi
    fi
    $MANTER || rm -rf "$RODADA/orquestrador" "$RODADA/RobotEye" "$RODADA/ferramentas"
    echo "Logs: $LOGS"
    exit "$codigo"
}
trap encerrar EXIT
trap 'echo "interrompido; parando e limpando..."; exit 130' INT TERM
# O bash só atende um sinal quando o comando em primeiro plano acaba, mas um
# `wait` ele interrompe na hora. Por isso tudo o que demora passa por aqui.
esperando() { "$@" & wait $!; }

# Uma homologação por vez: os nomes dos contêineres são fixos.
exec 8>>/var/tmp/atlas-homolog.trava
flock -n 8 || { echo "já há uma homologação rodando" >&2; exit 1; }
# A trava da máquina, dividida com o resto da equipe, vale até o fim: as provas
# medem tempo, e o disco ocupado por outro trabalho as faria reprovar.
TRAVA="$RAIZ/../.pesado"
[[ -e "$TRAVA" ]] || TRAVA=/dev/null
exec 9>>"$TRAVA"
flock -n 9 || { echo "esperando outro trabalho pesado terminar..."; esperando flock 9; }

RODADA="$(mktemp -d /var/tmp/atlas-homolog.XXXXXX)"
LOGS="$RODADA/logs"
export RODADA
mkdir -p "$LOGS" "$RODADA/orquestrador" "$RODADA/RobotEye"
export HOMOLOG_FERRAMENTAS="$RODADA/ferramentas"
export HOMOLOG_ORQUESTRADOR="$RODADA/orquestrador" HOMOLOG_ROBOTEYE="$RODADA/RobotEye"
COMPOSE=(docker compose -p atlas-homolog
    -f "$RODADA/orquestrador/cloud/docker-compose.yml" -f "$HOMOLOG_FERRAMENTAS/compose.yml")
export HOMOLOG_COMPOSE="${COMPOSE[*]}"

FALHAS=()
# resumo <nome>: totais, pulados e pastas sem teste, para não ficarem só no log.
resumo() {
    grep -E '^(SKIPPED|SEM TESTES|TESTE PULADO|--- )|[0-9]+ (passed|failed|skipped|error)|^    \[(AVISO |  OK  )\]' \
        "$LOGS/$1.log" | sed 's/^ */          /' || true
}
# etapa <nome> <comando...>: guarda a saída em log e anota se falhou.
etapa() {
    local nome="$1" inicio=$SECONDS; shift
    if "$@" >"$LOGS/$nome.log" 2>&1; then
        echo "    [  OK  ] $nome ($((SECONDS - inicio)) s)"
        resumo "$nome"
    else
        echo "    [FALHOU] $nome ($((SECONDS - inicio)) s); fim do log:"
        tail -n 15 "$LOGS/$nome.log" | sed 's/^/        /'
        resumo "$nome"
        return 1
    fi
}
# prova <nome> <comando...>: aparece na tela enquanto roda, e fica em log.
prova() { local nome="$1"; shift; "$@" | tee "$LOGS/provas-$nome.log"; }
# conferir <nome> <pid>: espera uma etapa que ficou em segundo plano.
conferir() { wait "$2" || FALHAS+=("$1"); }

echo "==> Fontes"
GIT=(git -C "$RAIZ")
# Aceita também a árvore de um `git merge-tree`, que não tem commit.
dizer() {
    git -C "$1" log -1 --format='%h %s' "$2" -- 2>/dev/null \
        || echo "árvore $(git -C "$1" rev-parse --verify --short "$2^{tree}")"
}
for ref in "$CORPO" "$NUVEM"; do echo "    orquestrador $ref = $(dizer "$RAIZ" "$ref")"; done
echo "    RobotEye $CARA = $(dizer "$ROBOTEYE" "$CARA")"
if ! ARVORE="$("${GIT[@]}" merge-tree --write-tree --name-only "$CORPO" "$NUVEM")"; then
    echo "    [FALHOU] corpo e nuvem têm conflito:"; echo "$ARVORE" | tail -n +2 | sed 's/^/        /'
    exit 1
fi
"${GIT[@]}" archive "$ARVORE" | tar x -C "$RODADA/orquestrador"
git -C "$ROBOTEYE" archive "$CARA" | tar x -C "$RODADA/RobotEye"
# As ferramentas são sempre as desta cópia, e não as das referências testadas.
cp -r "$RAIZ/scripts/homologacao" "$HOMOLOG_FERRAMENTAS"
cp "$RAIZ/scripts/testar.sh" "$RODADA/orquestrador/scripts/testar.sh"

senha() { openssl rand -hex 16; }
export CADDY_BIND=127.0.0.1 CADDY_PORT="${CADDY_PORT:-18088}"
export MQTT_USERNAME=homolog MQTT_PASSWORD="$(senha)" PGUSER=robo PGDATABASE=robo PGPASSWORD="$(senha)"
export API_PGUSER=robo_leitura API_PGPASSWORD="$(senha)" API_TOKEN="$(senha)"
(umask 077; for v in CADDY_BIND CADDY_PORT MQTT_USERNAME MQTT_PASSWORD PGUSER PGDATABASE PGPASSWORD \
    API_PGUSER API_PGPASSWORD API_TOKEN HOMOLOG_FERRAMENTAS HOMOLOG_ORQUESTRADOR HOMOLOG_ROBOTEYE; do
    echo "$v=${!v}"; done >"$RODADA/orquestrador/cloud/.env")
preparo() {
    docker volume create atlas-homolog-pip
    "${COMPOSE[@]}" down -v --remove-orphans
    docker run --rm --name atlas-homolog-senha --user "$(id -u):$(id -g)" \
        -v "$RODADA/orquestrador/cloud/mosquitto/config:/cfg" eclipse-mosquitto:2 \
        mosquitto_passwd -c -b /cfg/passwd "$MQTT_USERNAME" "$MQTT_PASSWORD"
    chmod 644 "$RODADA/orquestrador/cloud/mosquitto/config/passwd"
}
suite_cara() {
    docker build -q --target suites -t atlas-homolog-suites \
        -f "$HOMOLOG_FERRAMENTAS/pi.Dockerfile" "$HOMOLOG_FERRAMENTAS"
    docker run --rm --name atlas-homolog-suite-cara -v "$HOMOLOG_ROBOTEYE":/fonte:ro \
        -v atlas-homolog-pip:/root/.cache/pip -e SDL_VIDEODRIVER=dummy -e SDL_AUDIODRIVER=dummy \
        atlas-homolog-suites bash -c '
            set -eo pipefail; cp -r /fonte /w; cd /w
            /v/bin/pip install -q --disable-pip-version-check -e ".[dev]" "paho-mqtt>=2.1"
            (/v/bin/ruff check src tests && /v/bin/ruff format --check src tests && /v/bin/mypy) \
                >/tmp/estilo 2>&1 & estilo=$!
            falhou=0
            # Teste preso reprova, e o log diz em que linha ele parou. Sem -q: o
            # projeto já o põe, e dois escondem o total e o motivo dos pulados.
            timeout 300 /v/bin/python -m pytest -rs -o faulthandler_timeout=60 | tee /tmp/saida || falhou=1
            if grep -q "^SKIPPED" /tmp/saida; then echo "TESTE PULADO: RobotEye"; falhou=1; fi
            wait $estilo || falhou=1
            cat /tmp/estilo
            exit $falhou'
}
ambiente() {
    "${COMPOSE[@]}" build -q
    "${COMPOSE[@]}" up -d --wait --wait-timeout 240
    python3 "$HOMOLOG_FERRAMENTAS/tempos.py"
    no_pi bash /homologacao/instalar_pi.sh broker
    # O corpo com o Python do sistema e a ponte com o dela: um não toca no outro.
    no_pi bash /homologacao/instalar_pi.sh ponte & local ponte=$!
    no_pi bash /homologacao/instalar_pi.sh corpo
    wait "$ponte"
    "${COMPOSE[@]}" exec -d pi python3 /homologacao/servicos.py iniciar
}
no_pi() { "${COMPOSE[@]}" exec -T pi "$@"; }
# `set -e` não vale dentro de um `if`; por isso as etapas abrem outro bash.
export -f preparo suite_cara ambiente no_pi
isolado() { bash -c "set -euo pipefail; COMPOSE=(\$HOMOLOG_COMPOSE); $1"; }

esperando etapa preparo isolado preparo

echo "==> Suítes"
TESTAR_PIP_CACHE=atlas-homolog-pip etapa suites-orquestrador bash "$RODADA/orquestrador/scripts/testar.sh" & P1=$!
etapa suites-roboteye isolado suite_cara & P2=$!
conferir suites-orquestrador $P1
conferir suites-roboteye $P2
# Depois das suítes: tudo junto não cabe na memória e no disco desta máquina.
echo "==> Ambiente"
AMBIENTE=true
esperando etapa ambiente isolado ambiente || { AMBIENTE=false; FALHAS+=(ambiente); }

if $AMBIENTE; then
    # Só agora, sem as suítes: aqui se mede tempo de parada.
    echo "==> Comando: Bluetooth (simulado) até o motor (simulado)"
    esperando prova corpo no_pi /opt/ponte/bin/python /homologacao/provar_corpo.py || FALHAS+=(provas-corpo)
    echo "==> Dados: Pi até a API e o site"
    esperando prova nuvem python3 "$HOMOLOG_FERRAMENTAS/provar_nuvem.py" || FALHAS+=(provas-nuvem)
else
    echo "==> Provas de integração NÃO EXECUTADAS: o ambiente não subiu"
fi

cat <<'FIM'

Sem prova aqui, só no robô:
  - rádio Bluetooth, pareamento e o celular de verdade
  - GPIO, pulso, corrente, rodas e o motor parando quando o processo morre
  - GPS e Wi-Fi: os serviços sobem aqui, mas sem receptor na serial e sem nmcli
  - microfone, alto-falante, tela e o modelo de IA
  - systemd: ordem de subida, Type=notify e o vigia (WatchdogSec)
  - processador ARM: o python3-lgpio do apt é trocado por um compilado para x86
  - túnel da Cloudflare, VPN entre o Pi e a VM, e a VM
FIM
echo
if [[ ${#FALHAS[@]} -gt 0 ]]; then
    echo "FALHOU: ${FALHAS[*]}"
    exit 1
fi
echo "As provas de software passaram para os commits acima. Falta o robô."
