#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
case "$1" in
  setup)
    # Either database works: Docker Compose, or the PostgreSQL service ubuntu-prereqs.sh installs here.
    if ! { command -v docker >/dev/null && docker compose version >/dev/null 2>&1 && docker info >/dev/null 2>&1; } \
       && ! command -v pg_isready >/dev/null; then
      echo "No database found. Run ubuntu-prereqs.sh as root in Ubuntu (see README.md),"
      echo "or start Docker Desktop and enable WSL integration for Ubuntu in Settings > Resources > WSL integration."
      exit 1
    fi
    for cmd in git python3 curl unzip make gcc; do
      if ! command -v "$cmd" >/dev/null; then
        echo 'Install prerequisites in Ubuntu with sudo apt update && sudo apt install -y git python3 curl unzip build-essential ca-certificates'
        exit 1
      fi
    done
    python3 -c 'import sys; sys.exit(sys.version_info < (3,10))' || { echo "Use Ubuntu 24.04 with Python 3.10 or later."; exit 1; }
    read -r -p 'Paste your Windows WildStar or Patch folder path, then press Enter: ' folder
    folder=${folder//\"/}
    patch=$(wslpath -u "$folder")
    if [[ -d "$patch/Patch" ]]; then patch="$patch/Patch"; fi
    exec bash local.sh setup "$patch"
    ;;
  bot)
    read -r -p 'Press Enter to let whoever invites the companion lead it, or type exact character names (commas between): ' leader
    read -r -p 'Your faction (exile or dominion): ' faction
    exec bash local.sh bot --leader "${leader:-anyone}" --faction "${faction,,}" "${@:2}"
    ;;
  server|stop-db) exec bash local.sh "$1";;
  *) exit 1;;
esac
