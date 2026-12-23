#!/usr/bin/env bash
# Run from Linux (including Ubuntu under WSL2), with Docker Compose v2 or a local PostgreSQL 16.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
root=${BEZ_HOME:-"$HOME/.local/share/bez-companion"}
server="$root/bezgelor"
rev=4213475bd62cd7f371ee4fd0b37da30d01798f56
export BOTS=on BOTS_EXTERNAL=off BOTS_PORT=4510
export WORLD_PUBLIC_ADDRESS=127.0.0.1 WORLD_HOST=127.0.0.1 AUTH_HOST=127.0.0.1 REALM_HOST=127.0.0.1
export BEZGELOR_DATA_DIR="$root/data" BEZGELOR_TERRAIN_DIR="$root/terrain" COMPANION_TOKEN_FILE="$root/bot.token"
export POSTGRES_HOST=127.0.0.1
# Where the database lives is decided once, at the first setup, and remembered in db-mode, so a later
# run never opens an empty database in the other place. "docker" is the original Docker Compose
# container on port 5433. "local" is the PostgreSQL 16 service of this Linux system (ubuntu-prereqs.sh
# installs it and creates the role), on port 5432 unless BEZ_PG_PORT says otherwise.
docker_ready() { command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1 && docker info >/dev/null 2>&1; }
if [[ -f "$root/db-mode" ]]; then
  db_mode=$(<"$root/db-mode")
elif [[ ${BEZ_DB:-} == local || ${BEZ_DB:-} == docker ]]; then
  db_mode=$BEZ_DB
elif docker_ready; then
  db_mode=docker
else
  db_mode=local
fi
if [[ $db_mode == docker ]]; then
  export POSTGRES_PORT=5433 COMPOSE_PROJECT_NAME=bezcompanion
  db() { POSTGRES_PORT=127.0.0.1:5433 docker compose "$@"; }
else
  export POSTGRES_PORT=${BEZ_PG_PORT:-5432}
  db() {
    case "$1" in
      up)
        command -v pg_isready >/dev/null || {
          echo "PostgreSQL is not installed in this Linux system. Run ubuntu-prereqs.sh as root first (see README.md)."
          exit 1
        }
        if ! pg_isready -q -h 127.0.0.1 -p "$POSTGRES_PORT"; then
          sudo -n service postgresql start >/dev/null 2>&1 || true
          for _ in $(seq 30); do
            pg_isready -q -h 127.0.0.1 -p "$POSTGRES_PORT" && break
            sleep 1
          done
        fi
        pg_isready -q -h 127.0.0.1 -p "$POSTGRES_PORT" || {
          echo "PostgreSQL is not answering on 127.0.0.1:$POSTGRES_PORT. Start it with: sudo service postgresql start"
          exit 1
        }
        ;;
      stop) echo "The database is this Linux system's own PostgreSQL service. It stops with the WSL distribution; nothing to do." ;;
    esac
  }
fi
runtime() {
  if [[ $(uname -sm) == "Linux x86_64" && ( -e "$root/runtime/otp-installed" || ! -x "$(command -v mix || true)" ) ]]; then
    source "$here/toolchain.sh"
    install_toolchain
  elif command -v mise >/dev/null; then
    mise trust "$server/mise.toml"
    if [[ $1 == setup ]]; then mise install; fi
    eval "$(mise env -s bash)"
  fi
  command -v mix >/dev/null || { echo "Install mise or Elixir 1.19.6 / OTP 28 first."; exit 1; }
}
case "${1:-}" in
  setup)
    patch=$(realpath "${2:?Pass the path to WildStar/Patch}")
    for f in ClientData{,EN}.{index,archive}; do
      [[ -s "$patch/$f" ]] || { echo "Missing $patch/$f"; exit 1; }
    done
    mkdir -p "$root"
    [[ -f "$root/db-mode" ]] || echo "$db_mode" > "$root/db-mode"
    if [[ ! -d "$server/.git" ]]; then
      git init "$server"
      git -C "$server" remote add origin https://github.com/jrimmer/bezgelor.git
    fi
    cd "$server"
    if ! git rev-parse --verify HEAD >/dev/null 2>&1; then
      git fetch --depth 1 origin "$rev"
      git checkout --detach "$rev"
    fi
    [[ $(git rev-parse HEAD) == "$rev" ]] || { echo "Unexpected server revision"; exit 1; }
    runtime setup
    chmod 755 docker/postgres/init
    chmod 644 docker/postgres/init/*.sql
    db up -d --wait --wait-timeout 90
    # With the terrain heights: without them a bot's height is a straight line between the ends of a
    # walk, so a follower floats over dips and sinks into hills.
    if [[ ! -f "$root/extracted-terrain-$rev" ]]; then
      python3 -I tools/extract/extract_all.py --client-dir "$patch" --out "$BEZGELOR_DATA_DIR" \
        --terrain --terrain-out "$BEZGELOR_TERRAIN_DIR"
      touch "$root/extracted-$rev" "$root/extracted-terrain-$rev"
    fi
    mix local.hex --if-missing --force
    mix local.rebar --if-missing --force
    mix deps.get
    mix compile
    (cd apps/bezgelor_db && mix ecto.create && mix ecto.migrate && mix run --no-start "$here/bootstrap.exs")
    (cd apps/bezgelor_portal && mix assets.setup && mix assets.build)
    echo "Setup completed. Run bash local.sh server."
    ;;
  server)
    cd "$server"
    runtime server
    db up -d --wait --wait-timeout 90
    exec mix run --no-start --no-halt "$here/realm.exs"
    ;;
  bot)
    shift
    export BOTLINK_TOKEN="$(cat "$COMPANION_TOKEN_FILE")"
    exec python3 -u "$here/companion.py" "$@"
    ;;
  stop-db) cd "$server"; db stop ;;
  *) echo 'Usage: bash local.sh setup /path/to/WildStar/Patch | server | bot --leader "Name Surname" --faction exile | stop-db';;
esac
