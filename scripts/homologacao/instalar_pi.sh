#!/usr/bin/env bash
# Roda DENTRO do contêiner do Pi: instala como a documentação manda instalar.
#   instalar_pi.sh broker | corpo | ponte
set -euo pipefail
PI=/home/setrem/setrem-robot/pi   # o caminho das unidades systemd

case "$1" in
broker)
    # docs do repositório: pi/mosquitto/apt/robo.conf.example + bridge.conf.example
    cp /fontes/orquestrador/pi/mosquitto/apt/robo.conf.example /etc/mosquitto/conf.d/robo.conf
    sed -e "s/SUBSTITUA_VM_HOST/mosquitto/" -e "s/SUBSTITUA_USUARIO/$MQTT_USERNAME/" \
        -e "s/SUBSTITUA_SENHA/$MQTT_PASSWORD/" \
        /fontes/orquestrador/pi/mosquitto/config/conf.d/bridge.conf.example \
        > /etc/mosquitto/conf.d/bridge.conf
    if grep -v '^ *#' /etc/mosquitto/conf.d/bridge.conf | grep SUBSTITUA_; then
        echo "bridge.conf.example tem campo que este script não preenche" >&2
        exit 1
    fi
    python3 /homologacao/servicos.py broker
    ;;
corpo)
    mkdir -p "$(dirname "$PI")"
    cp -r /fontes/orquestrador/. "$(dirname "$PI")"
    "$PI/scripts/install.sh"
    chown -R setrem: /home/setrem
    ;;
ponte)
    cp -r /fontes/RobotEye /opt/RobotEye
    python3 -m venv /opt/ponte
    # O extra [ble] traz o bluezero, que só serve com rádio. O resto é igual.
    /opt/ponte/bin/pip install -q --disable-pip-version-check /opt/RobotEye "paho-mqtt>=2.1"
    ;;
*)
    echo "etapa desconhecida: $1" >&2
    exit 1
    ;;
esac
