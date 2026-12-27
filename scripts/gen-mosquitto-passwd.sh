#!/usr/bin/env bash
#
# Gera/atualiza o arquivo de senhas (passwd) do broker REMOTO.
#
# USO:
#   ./scripts/gen-mosquitto-passwd.sh <USUARIO> <SENHA>
#
# Exemplo:
#   ./scripts/gen-mosquitto-passwd.sh robo_pie 'umaSenhaForteAqui'
#
# O MESMO usuário/senha deve ir no bridge.conf do lado local
# (remote_username / remote_password).

set -euo pipefail

USUARIO="${1:?Informe o usuario. Ex: ./scripts/gen-mosquitto-passwd.sh robo_pie senha}"
SENHA="${2:?Informe a senha.}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CFG_DIR="$ROOT/cloud/mosquitto/config"
mkdir -p "$CFG_DIR"

# -c cria o arquivo e apaga o que houver nele: só na primeira vez. Depois, os
# outros usuários ficam. -b recebe a senha por argumento (batch).
CRIAR=()
[ -f "$CFG_DIR/passwd" ] || CRIAR=(-c)
docker run --rm \
  -v "$CFG_DIR:/cfg" \
  eclipse-mosquitto:2 \
  mosquitto_passwd "${CRIAR[@]}" -b /cfg/passwd "$USUARIO" "$SENHA"

# Pelo contêiner: o arquivo sai como root, e só ele muda a permissão. Sem ela,
# o broker, que não roda como root, não lê o arquivo.
docker run --rm -v "$CFG_DIR:/cfg" eclipse-mosquitto:2 chmod 644 /cfg/passwd

echo ""
echo "Arquivo de senha gerado em: $CFG_DIR/passwd"
echo "Use o MESMO par usuario/senha no bridge.conf local:"
echo "   remote_username $USUARIO"
echo "   remote_password <a senha que você definiu>"