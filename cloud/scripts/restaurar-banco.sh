#!/usr/bin/env bash
# Restaura uma cópia de backup-banco.sh num banco NOVO, ao lado do que está em uso.
#
#   ./cloud/scripts/restaurar-banco.sh ARQUIVO [banco]     padrão: robo_restaurado
#
# Nunca escreve no banco em uso, então serve de ensaio com o sistema no ar. Para
# colocar o restaurado no lugar do outro, ver docs/setup-cloud.md.
set -euo pipefail

arquivo="${1:?informe o arquivo .dump}"
destino="${2:-robo_restaurado}"
conteiner="${BANCO_CONTEINER:-timescaledb}"
[[ "$destino" =~ ^[a-z_][a-z0-9_]*$ ]] || { echo "Nome de banco inválido: $destino" >&2; exit 1; }
[[ "$(basename "$arquivo")" =~ -ts([0-9.]+)\.dump$ ]] || {
  echo "O nome do arquivo precisa terminar em -ts<versão>.dump, como o backup o criou." >&2; exit 1; }
versao="${BASH_REMATCH[1]}"
test -r "$arquivo"

# no <programa> <argumentos>: roda no contêiner, com o usuário dono do banco.
no() { docker exec -i "$conteiner" sh -c 'p="$1"; shift; exec "$p" -U "$POSTGRES_USER" "$@"' sh "$@"; }
sql() { no psql -d "$destino" -v ON_ERROR_STOP=1 -AtXqc "$1"; }

# Falha se já existir: nada é sobrescrito. O template0 é o que vem sem a
# extensão; no outro a imagem já a instalou, na versão dela.
no createdb -T template0 "$destino"
trap 'echo "Não restaurou; apagando o banco $destino, criado agora." >&2; no dropdb --force "$destino"' EXIT
sql "CREATE EXTENSION timescaledb VERSION '$versao'"
sql "SELECT timescaledb_pre_restore()" >/dev/null
no pg_restore -d "$destino" --exit-on-error <"$arquivo"
sql "SELECT timescaledb_post_restore()" >/dev/null
sql "ANALYZE telemetria"
trap - EXIT

echo "Restaurado em $destino:"
sql "SELECT count(*) || ' linhas, de ' || coalesce(min(ts)::text, '-') || ' a ' || coalesce(max(ts)::text, '-') FROM telemetria"
