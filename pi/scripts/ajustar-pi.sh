#!/usr/bin/env bash
#
# Ajustes do sistema do Raspberry Pi 5 do robô. Pode rodar de novo à vontade: o
# que já está feito é pulado. Não instala nem atualiza pacote.
#
#   ./pi/scripts/ajustar-pi.sh --mostrar           só diz o que faria
#   sudo ./pi/scripts/ajustar-pi.sh                aplica
#   sudo ./pi/scripts/ajustar-pi.sh --desfazer     volta o que este script mudou
#   sudo ./pi/scripts/ajustar-pi.sh --bateria-recarregavel-ml2020
#                                                  aplica e liga a carga da
#                                                  bateria do relógio
#
# O que muda:
#   1. pi-temp-log desligado: gravava no cartão a cada minuto, e a temperatura já
#      vai na telemetria.
#   2. NetworkManager-wait-online desligado: ~10 s de boot. O broker é local e a
#      bridge tenta de novo sozinha; o atualizador da face também.
#   3. Controle de memória do kernel ligado: sem ele, o MemoryMax das units não
#      vale. O firmware passa cgroup_disable=memory; o cgroup_enable=memory do
#      cmdline.txt vem depois e ganha.
#
# PERIGO: a carga só serve para bateria RECARREGÁVEL de lítio-manganês (ML-2020,
# a oficial). CR2032, CR2020 e outras comuns podem vazar ou explodir se
# carregadas. Na dúvida, não use a opção.
#
# Os itens 3 e a bateria valem depois de reiniciar o Pi. Antes de mudar um
# arquivo de boot, a cópia fica ao lado, com .antes-ajuste e a data no nome. Se
# o Pi não ligar, ponha o cartão num PC e volte essa cópia.

set -euo pipefail

BOOT="${BOOT_DIR:-/boot/firmware}"
ESTADO="${ESTADO_DIR:-/var/lib/ajustar-pi}"
RC_LOCAL="${RC_LOCAL:-/etc/rc.local}"
FEITO="$ESTADO/feito"  # o que foi mudado, uma linha por item
CARGA="dtparam=rtc_bbat_vchg=3000000"

# Quem espera a rede e foi conferido: todos sobem e se viram sem ela.
CONHECIDOS='^(mosquitto|ollama|docker|roboteye.*|robo-.*|cloud-.*|apt-daily.*|tailscaled|NetworkManager-wait-online)\.(service|target|timer)$'

mostrar=false desfazer=false bateria=false
for opcao in "$@"; do
    case "$opcao" in
        --mostrar) mostrar=true ;;
        --desfazer) desfazer=true ;;
        --bateria-recarregavel-ml2020) bateria=true ;;
        -h|--help) sed -n '2,/^$/p' "$0"; exit 0 ;;
        *) echo "opção desconhecida: $opcao (use --help)" >&2; exit 1 ;;
    esac
done

if ! $mostrar && [ "$(id -u)" -ne 0 ]; then
    echo "rode com sudo, ou use --mostrar para só ver o que mudaria" >&2
    exit 1
fi

cmdline="$BOOT/cmdline.txt"
config="$BOOT/config.txt"

# Põe <arquivo>.novo no lugar de <arquivo>, de uma vez: falta de luz no meio não
# deixa o arquivo de boot pela metade.
assumir() { [ -s "$1.novo" ] && sync && mv "$1.novo" "$1" && sync; }

# editar <arquivo> <sed...>
editar() { sed "${@:2}" "$1" > "$1.novo" && assumir "$1"; }

voltar() {
    case "$1" in
        cmdline) editar "$cmdline" -E 's/ cgroup_enable=memory([[:space:]]|$)/\1/' ;;
        # Sai o bloco inteiro que a ida pôs. Se alguém escreveu logo depois dele,
        # sai só a carga: o [all] vale para as linhas dessa pessoa.
        bateria) editar "$config" -zE \
                     "s/\n\[all\]\n$CARGA\n(\[|\$)/\1/; t; s/(^|\n)$CARGA(\n|\$)/\1/" \
                     && ! grep -E '^[^#]*rtc_bbat_vchg' "$config" ;;
        unit)    systemctl enable ${3:-} "$2" ;;
    esac
}

if $desfazer; then
    [ -s "$FEITO" ] || { echo "nada a desfazer"; exit 0; }
    if $mostrar; then echo "voltaria:"; sort -u "$FEITO"; exit 0; fi
    # Boot primeiro: é o que pode impedir o Pi de ligar. Uma falha não segura o
    # resto, e só ela fica anotada para a próxima tentativa.
    faltou=""
    while read -r item; do
        if voltar $item; then
            echo "  [voltou] $item"
        else
            echo "  [NÃO voltou: $item]" >&2
            faltou+="$item"$'\n'
        fi
    done < <(sort -u "$FEITO" | grep -v '^unit' || true; sort -u "$FEITO" | grep '^unit' || true)
    sync
    printf '%s' "$faltou" > "$FEITO.novo"
    mv "$FEITO.novo" "$FEITO"
    echo "Reinicie o Pi para os arquivos de boot valerem."
    [ -z "$faltou" ] || { echo "Parte não voltou (acima). Rode --desfazer de novo." >&2; exit 1; }
    exit 0
fi

feito()  { echo "  [já está] $*"; }
pulado() { echo "  [pulado]  $*"; }
muda()   { if $mostrar; then echo "  [mudaria] $*"; else echo "  [mudando] $*"; fi; }

# A volta é anotada ANTES da mudança: se algo parar no meio, ela já existe.
anotar() { mkdir -p "$ESTADO"; echo "$1" >> "$FEITO"; }

desligar() {
    local unit="$1" situacao
    situacao="$(systemctl is-enabled "$unit" 2>/dev/null || true)"
    case "$situacao" in
        ""|not-found) feito "$unit não existe aqui"; return ;;
        disabled|masked) feito "$unit desligado"; return ;;
        enabled) ;;
        *) pulado "$unit está como '$situacao'; confira à mão"; return ;;
    esac
    muda "desligar $unit"
    $mostrar && return
    anotar "unit $unit${2:+ $2}"
    systemctl disable $2 "$unit"
}

# trocar <arquivo> <item a anotar>: o conteúdo novo já está em <arquivo>.novo
trocar() {
    local arquivo="$1" copia
    copia="$arquivo.antes-ajuste-$(date +%Y%m%d-%H%M%S)"
    cp "$arquivo" "$copia"
    anotar "$2"
    assumir "$arquivo"
    echo "            cópia de antes: $copia"
}

echo "1. Registro de temperatura no cartão"
desligar pi-temp-log.timer --now
desligar pi-temp-log.service --now

echo "2. Espera da rede no boot"
dependem="$(systemctl show -p WantedBy -p RequiredBy -p Before --value network-online.target \
    | tr ' ' '\n' | grep . | grep -v '^shutdown.target$' | sort -u || true)"
estranhos="$(grep -vE "$CONHECIDOS" <<< "$dependem" | grep . || true)"
# A unit rc-local vem de fábrica no Debian e só roda se este arquivo for
# executável. Se for, não dá para saber o que ele faz sem rede.
[ -x "$RC_LOCAL" ] || estranhos="$(grep -vx 'rc-local.service' <<< "$estranhos" || true)"
echo "  esperam a rede: $(tr '\n' ' ' <<< "${dependem:-ninguém}")"
if [ -n "$estranhos" ]; then
    pulado "não sei se estes aguentam subir sem rede:" $estranhos
else
    desligar NetworkManager-wait-online.service ""
fi

echo "3. Controle de memória do kernel"
if [ ! -f "$cmdline" ]; then
    pulado "$cmdline não existe"
elif [ "$(grep -c . "$cmdline")" -ne 1 ] || ! grep -q 'root=' "$cmdline"; then
    pulado "$cmdline não tem a linha única com root= que eu esperava; confira à mão"
elif grep -q 'cgroup_disable=' "$cmdline"; then
    pulado "alguém pôs cgroup_disable= no $cmdline; confira à mão"
elif grep -qE '(^|[[:space:]])cgroup_enable=memory([[:space:]]|$)' "$cmdline"; then
    feito "cgroup_enable=memory no $cmdline"
else
    muda "acrescentar cgroup_enable=memory ao $cmdline"
    if ! $mostrar; then
        # No fim do texto, antes do que houver de espaço e quebra de linha.
        sed -E '/[^[:space:]]/ s/([[:space:]]*)$/ cgroup_enable=memory\1/' "$cmdline" > "$cmdline.novo"
        trocar "$cmdline" cmdline
    fi
fi

echo "4. Carga da bateria do relógio"
if ! $bateria; then
    pulado "só com --bateria-recarregavel-ml2020; em bateria comum é perigoso"
elif [ ! -f "$config" ]; then
    pulado "$config não existe"
elif grep -qx "$CARGA" "$config"; then
    feito "$CARGA no $config"
elif grep -qE '^[^#]*rtc_bbat_vchg' "$config"; then
    pulado "o $config já define rtc_bbat_vchg com outro valor; confira à mão"
else
    muda "acrescentar $CARGA ao $config (SÓ bateria recarregável ML-2020)"
    # [all]: sem ele, a linha herdaria o filtro da última seção do arquivo.
    if ! $mostrar; then
        { cat "$config"; printf '\n[all]\n%s\n' "$CARGA"; } > "$config.novo"
        trocar "$config" bateria
    fi
fi

echo
if $mostrar; then
    echo "Nada foi mudado."
else
    echo "Pronto. Para voltar: sudo $0 --desfazer"
    echo "Depois de reiniciar (sudo reboot), confira a memória com:"
    echo "   grep memory /sys/fs/cgroup/cgroup.controllers"
fi
