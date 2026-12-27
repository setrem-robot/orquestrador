#!/usr/bin/env bash
# Copia o banco da telemetria para um arquivo e apaga as cópias mais antigas.
#
#   ./cloud/scripts/backup-banco.sh [pasta]     padrão: cloud/backups
#   GUARDAR=30 ./cloud/scripts/backup-banco.sh  quantas cópias ficam (padrão: 14)
#
# Roda com o sistema no ar. Restaurar: restaurar-banco.sh. Ver docs/setup-cloud.md.
set -euo pipefail
umask 077

pasta="${1:-$(dirname "${BASH_SOURCE[0]}")/../backups}"
guardar="${GUARDAR:-14}"
conteiner="${BANCO_CONTEINER:-timescaledb}"
[[ "$guardar" =~ ^[1-9][0-9]*$ ]] || { echo "GUARDAR precisa ser um número maior que zero." >&2; exit 1; }

mkdir -p "$pasta"
pasta="$(realpath "$pasta")"
parcial="$(mktemp "$pasta/.parcial-XXXXXX")"
trap 'rm -f "$parcial"' EXIT

# A versão vai no nome: restaurar exige a mesma versão do TimescaleDB.
versao="$(docker exec "$conteiner" sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -AtXc \
  "SELECT extversion FROM pg_extension WHERE extname = '\''timescaledb'\''"')"
[[ -n "$versao" ]] || { echo "O banco não tem a extensão timescaledb." >&2; exit 1; }

docker exec "$conteiner" sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' >"$parcial"
# Lê o arquivo inteiro: uma cópia cortada no meio não pode valer como cópia,
# nem empurrar uma boa para fora.
docker exec -i "$conteiner" pg_restore -f /dev/null <"$parcial"
sync "$parcial"
arquivo="$pasta/robo-$(date +%Y%m%d-%H%M%S)-ts$versao.dump"
mv "$parcial" "$arquivo"
echo "Cópia pronta: $arquivo ($(du -h "$arquivo" | cut -f1))"

# O nome começa pela data: em ordem inversa, as que sobram são as mais antigas.
mapfile -t copias < <(find "$pasta" -maxdepth 1 -name 'robo-*.dump' | sort -r)
for velha in "${copias[@]:guardar}"; do
  rm -f "$velha"
  echo "Apagada: $velha"
done
