#!/usr/bin/env bash
# One-time preparation of Ubuntu 24.04 under WSL 2, without Docker. Run it as root, from Windows:
#
#   wsl.exe --distribution Ubuntu-24.04 --user root --exec bash ./ubuntu-prereqs.sh
#
# It installs the build tools and PostgreSQL 16 from Ubuntu's own packages and creates the database
# role the server's development configuration expects (bezgelor / bezgelor_dev, the public default of
# the upstream repository). PostgreSQL listens on 127.0.0.1 only, which is Ubuntu's default.
# Running it again changes nothing that is already in place and never touches an existing database.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run this as root (see the first lines of this file)."; exit 1; }
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y git python3 curl unzip build-essential ca-certificates inotify-tools postgresql-16
service postgresql start
for _ in $(seq 30); do
  pg_isready -q -h 127.0.0.1 -p "${BEZ_PG_PORT:-5432}" && break
  sleep 1
done
pg_isready -h 127.0.0.1 -p "${BEZ_PG_PORT:-5432}"
runuser -u postgres -- psql -v ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'bezgelor') THEN
    CREATE ROLE bezgelor LOGIN CREATEDB PASSWORD 'bezgelor_dev';
  END IF;
END
$$;
SQL
echo "Ubuntu is ready. Next: 1-Setup.cmd"
