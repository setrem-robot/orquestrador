#!/usr/bin/env bash
#
# Instala os serviços do Pi num único virtualenv compartilhado e
# registra cada serviço no systemd (requer sudo).
#
# Um venv só para todos os serviços faz sentido aqui: eles compartilham a lib
# robo-common e rodam na mesma máquina. A ordem importa: o robo-common (lib
# compartilhada) é instalado em modo editável PRIMEIRO; assim, quando
# instalamos cada serviço, o pip já encontra a dependência satisfeita e não
# tenta baixá-la do PyPI.
#
# USO (no Raspberry Pi, a partir da raiz do repo):
#   ./pi/scripts/install.sh                        instala os cinco
#   ./pi/scripts/install.sh orquestrador motores   só esses, sem tocar no resto
#
# Rode como o usuário que vai ser dono dos serviços, sem sudo na frente: o
# script pede sudo quando precisa.
#
# Rode novamente sempre que atualizar o código, mudar dependências ou adicionar
# um serviço: os que já estavam no ar são reiniciados.
#
# Dependências de sistema necessárias (instale antes de rodar este script):
#   sudo apt install python3-gpiozero python3-lgpio -y   # para o serviço motores

set -euo pipefail

case "${1:-}" in
    -h|--help) sed -n '2,23p' "$0"; exit 0 ;;
    -*)        echo "opcao desconhecida: $1 (use --help)" >&2; exit 1 ;;
esac

# Raiz de "pi/" (uma pasta acima deste script).
PI_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMMON_DIR="$PI_ROOT/services/_common"
VENV="$PI_ROOT/.venv"
SYSTEMD_DIR="$PI_ROOT/systemd"

# Serviços a instalar (pastas em pi/services/). Acrescente novos serviços aqui.
SERVICOS=(orquestrador gps wifi motores telemetria)

# Mapa serviço → nome do arquivo .service (sem extensão).
declare -A SYSTEMD_SERVICES=(
    [orquestrador]="robo-orquestrador"
    [gps]="robo-gps"
    [wifi]="robo-wifi"
    [motores]="robo-motores"
    # Saúde do próprio Pi. Sem hardware: só lê /proc e chama vcgencmd, então
    # sobe em qualquer Pi mesmo sem GPS ou motores ligados.
    [telemetria]="robo-telemetria"
)

if [ $# -gt 0 ]; then
    for servico in "$@"; do
        [ -n "${SYSTEMD_SERVICES[$servico]:-}" ] || {
            echo "serviço desconhecido: $servico (há: ${SERVICOS[*]})" >&2; exit 1
        }
    done
    SERVICOS=("$@")
fi

# Dono dos serviços que não precisam de root.
USUARIO="${SUDO_USER:-$(id -un)}"

# O lgpio não tem pacote pronto no PyPI para toda versão do Python, e compilar
# exige swig. O do apt serve; conferir agora evita parar com metade instalada.
if [[ " ${SERVICOS[*]} " == *" motores "* ]] && ! python3 -c "import gpiozero, lgpio" 2>/dev/null; then
    echo "faltam as bibliotecas de GPIO para o serviço motores:" >&2
    echo "   sudo apt install python3-gpiozero python3-lgpio" >&2
    exit 1
fi

echo ">> Criando virtualenv compartilhado em $VENV"
# --system-site-packages: é o que deixa o venv usar o lgpio instalado pelo apt.
python3 -m venv --system-site-packages "$VENV"

echo ">> Atualizando pip"
"$VENV/bin/pip" install --upgrade pip >/dev/null

echo ">> Instalando robo-common (editável)"
"$VENV/bin/pip" install -e "$COMMON_DIR"

for servico in "${SERVICOS[@]}"; do
  echo ">> Instalando $servico (editável)"
  "$VENV/bin/pip" install -e "$PI_ROOT/services/$servico"
done

echo ""
echo "Pronto. Entrypoints disponíveis em $VENV/bin/ :"
for servico in "${SERVICOS[@]}"; do
  # O entrypoint usa hífen no lugar do underscore (ver pyproject de cada um).
  echo "   ${servico//_/-}"
done

# ------------------------------------------------------------------
# Instalação no systemd (só executa se o systemd estiver disponível)
# ------------------------------------------------------------------
if command -v systemctl &>/dev/null && [ -d /etc/systemd/system ]; then
    echo ""
    echo ">> Instalando serviços no systemd (requer sudo)..."
    for servico in "${SERVICOS[@]}"; do
        svc="${SYSTEMD_SERVICES[$servico]:-}"
        [ -z "$svc" ] && continue
        src="$SYSTEMD_DIR/$svc.service"
        if [ ! -f "$src" ]; then
            echo "   AVISO: $src não encontrado; pulando."
            continue
        fi
        dst="/etc/systemd/system/$svc.service"
        # Troca o caminho e o usuário do modelo pelos desta máquina.
        sed -e "s|/home/setrem/setrem-robot/pi|$PI_ROOT|g" -e "s|^User=setrem$|User=$USUARIO|" "$src" | sudo tee "$dst" >/dev/null
        echo "   Instalado: $dst"
    done

    sudo systemctl daemon-reload

    echo ">> Habilitando e iniciando serviços..."
    for servico in "${SERVICOS[@]}"; do
        svc="${SYSTEMD_SERVICES[$servico]:-}"
        [ -z "$svc" ] && continue
        sudo systemctl enable "$svc"
        # `restart` e não `--now`: quem já estava no ar precisa do código novo.
        sudo systemctl restart "$svc"
        echo "   $svc: habilitado e iniciado."
    done
else
    echo ""
    echo "systemd não detectado; pulando instalação dos serviços."
    echo "Para instalar manualmente:"
    echo "   sudo cp $SYSTEMD_DIR/<servico>.service /etc/systemd/system/"
    echo "   sudo systemctl daemon-reload && sudo systemctl enable --now <servico>"
fi

echo ""
echo "Os comandos do app chegam pelo Bluetooth do próprio Pi. Quem os recebe"
echo "e publica em robo/comando/entrada é o serviço roboteye-ble, do outro"
echo "repositório:  ./scripts/setup-raspberry-pi.sh --bluetooth-app --service"
echo ""

echo "Lembre-se: para acessar a serial (GPS) o usuário precisa estar"
echo "no grupo 'dialout':"
echo "   sudo usermod -aG dialout \$USER   (e reabrir a sessão)"
