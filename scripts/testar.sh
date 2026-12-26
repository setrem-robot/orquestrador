#!/usr/bin/env bash
#
# Roda todos os testes do repositório de uma vez.
#
#   ./scripts/testar.sh            tudo
#   ./scripts/testar.sh pi         só os serviços do Raspberry Pi
#   ./scripts/testar.sh api        só a API da nuvem
#   ./scripts/testar.sh ingestor   só o ingestor e os scripts da nuvem
#   ./scripts/testar.sh site       só as páginas
#
# NÃO INSTALA NADA NA SUA MÁQUINA. Tudo roda dentro de um container Python
# descartável, com o repositório montado. Isso existe por dois motivos:
#
#   1. A versão do Python da sua distro não é a do robô, e um teste que passa
#      aqui e falha lá é pior do que teste nenhum.
#   2. Instalar cinco pacotes editáveis no Python do sistema é o tipo de coisa
#      que quebra outra coisa três semanas depois, longe da causa.
#
# Se você não tem Docker, o README mostra o caminho com venv à mão — dá no
# mesmo, só é mais passo.
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGEM="python:3.12-slim"
ALVO="${1:-tudo}"

BOLD=$(tput bold 2>/dev/null || true)
RESET=$(tput sgr0 2>/dev/null || true)
VERDE=$(tput setaf 2 2>/dev/null || true)
VERMELHO=$(tput setaf 1 2>/dev/null || true)

passo() { echo; echo "${BOLD}==> $*${RESET}"; }
ok()    { echo "    ${VERDE}[ ok ]${RESET} $*"; }
falha() { echo "    ${VERMELHO}[falha]${RESET} $*" >&2; }

command -v docker >/dev/null 2>&1 || {
    echo "Docker não encontrado."
    echo "Instale com  sudo ./cloud/scripts/instalar-docker-wsl.sh"
    echo "ou rode os testes à mão — o README mostra como."
    exit 1
} >&2

FALHOU=0
LOGS="$(mktemp -d)"
trap 'rm -rf "${LOGS}"' EXIT
# `-a`: pega também o container que ainda está sendo criado.
trap 'docker ps -aq --filter "name=atlas-homolog-suite-.*-$$" | xargs -r docker rm -f >/dev/null; exit 130' INT TERM

# O repositório entra só para leitura e é copiado lá dentro: o container roda
# como root, e o que ele gravasse aqui você não conseguiria apagar.
# TESTAR_PIP_CACHE: volume opcional do Docker, para não baixar tudo de novo.
rodar() {
    local nome="$1" imagem="$2" roteiro="$3"
    docker run --rm --name "atlas-homolog-suite-${nome}-$$" -v "${RAIZ}":/repo:ro \
        ${TESTAR_PIP_CACHE:+-v "${TESTAR_PIP_CACHE}":/root/.cache/pip} \
        "${imagem}" bash -c '
            set -eo pipefail
            mkdir /w; cd /repo; cp -r pi cloud site scripts /w; cd /w
            instalar() { pip install -q --no-compile --root-user-action=ignore --disable-pip-version-check "$@"; }
            falhou=0
            # suite <pasta>: roda os testes dela e segue, para uma falha não
            # esconder as outras. Pasta sem testes e teste pulado reprovam: aqui
            # tem tudo o que eles pedem, então sumir teste é defeito.
            suite() {
                echo "--- $1 ---"
                if [ ! -d "$1/tests" ]; then echo "SEM TESTES: $1"; falhou=1; return; fi
                (cd "$1" && timeout 300 python -m pytest -q -rs -o faulthandler_timeout=60 tests) \
                    | tee /tmp/saida || falhou=1
                if grep -q "^SKIPPED" /tmp/saida; then echo "TESTE PULADO: $1"; falhou=1; fi
            }
            '"${roteiro}"'
            exit $falhou'
}

# --- serviços do Pi ---------------------------------------------------------
# O mosquitto é para o teste que sobe a configuração do robô num broker real;
# sem ele esse teste seria pulado.
testar_pi() {
    rodar pi "${IMAGEM}" '
        apt-get update -qq
        apt-get install -y -qq --no-install-recommends mosquitto >/dev/null 2>&1
        instalar -e pi/services/_common pytest
        for s in motores orquestrador gps wifi telemetria; do instalar -e "pi/services/$s"; done
        for s in _common motores orquestrador gps wifi telemetria; do suite "pi/services/$s"; done
        suite pi/scripts'
}

# --- API da nuvem -----------------------------------------------------------
# `requirements-dev.txt` e não `requirements.txt` + pytest: a suíte usa o
# `TestClient` do FastAPI, que precisa de um cliente HTTP que a API não usa.
testar_api() {
    rodar api "${IMAGEM}" 'instalar -r cloud/api/requirements-dev.txt; suite cloud/api'
}

testar_ingestor() {
    rodar ingestor "${IMAGEM}" '
        instalar -r cloud/ingestor/requirements.txt pytest
        suite cloud/ingestor
        suite cloud/scripts'
}

testar_site() {
    rodar site node:22-slim '
        for t in scripts/testar-site.mjs scripts/testar-completo.mjs; do
            echo "--- $t ---"; node "$t" || falhou=1
        done'
}

case "${ALVO}" in
    tudo) PARTES=(pi api ingestor site) ;;
    pi|api|ingestor|site) PARTES=("${ALVO}") ;;
    *)    echo "alvo desconhecido: ${ALVO} (use: tudo | pi | api | ingestor | site)" >&2; exit 1 ;;
esac

# Uma não depende da outra: rodam ao mesmo tempo, e cada saída sai inteira.
declare -A TAREFA
for parte in "${PARTES[@]}"; do
    "testar_${parte}" >"${LOGS}/${parte}" 2>&1 &
    TAREFA[${parte}]=$!
done
for parte in "${PARTES[@]}"; do
    passo "${parte}"
    codigo=0
    wait "${TAREFA[${parte}]}" || codigo=$?
    cat "${LOGS}/${parte}"
    if [[ ${codigo} -eq 0 ]]; then ok "${parte}"; else falha "${parte}"; FALHOU=1; fi
done

echo
if [[ ${FALHOU} -eq 0 ]]; then
    echo "${VERDE}${BOLD}Tudo passou.${RESET}"
else
    echo "${VERMELHO}${BOLD}Alguma coisa falhou — o log acima diz o quê.${RESET}"
fi
exit ${FALHOU}
