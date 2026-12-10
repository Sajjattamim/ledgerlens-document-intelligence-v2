#!/bin/bash
# Re-run the actual auth/key contract on an empty, private PostgreSQL 16 cluster. No live database or credentials.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
pg=$(pg_config --bindir); for exe in initdb pg_ctl createdb; do test -x "$pg/$exe" || exit 2; done
py=${LEDGERLENS_TEST_PYTHON:-$here/.venv/bin/python}
tmp=${TMPDIR:-$HOME/.cache}; mkdir -p "$tmp"; base=$(mktemp -d "$tmp/ledgerlens-pg-check.XXXXXXXX")
port=25947
aspg=(); if [[ $(id -u) = 0 ]]; then
    user=$(stat -c %U "$tmp"); if [[ $user = root ]]; then user=postgres; fi
    runuser -u "$user" -- test -x "$tmp" || { printf 'Select a scratch directory accessible to an unprivileged PostgreSQL test user.\n' >&2; rmdir "$base"; exit 2; }
    chown "$user" "$base"; aspg=(runuser -u "$user" --)
fi
sock=$base/s; "${aspg[@]}" mkdir -m700 "$sock"
# A Unix socket name has a short length limit; refuse impossible configurations early.
[[ ${#sock} -lt 89 ]] || { printf 'Temporary directory path too long for private PostgreSQL socket.\n' >&2; exit 2; }
cleanup(){ "${aspg[@]}" "$pg/pg_ctl" -D "$base/pg" -m fast stop >/dev/null 2>&1 || true; rm -rf -- "$base"; }
trap cleanup EXIT
"${aspg[@]}" "$pg/initdb" -D "$base/pg" -U qa --no-locale -E UTF8 --auth-local=trust --auth-host=reject > "$base/init.log"
"${aspg[@]}" "$pg/pg_ctl" -D "$base/pg" -l "$base/server.log" -o "-k $sock -p $port -c listen_addresses='' -c max_connections=20" -w start >/dev/null
"${aspg[@]}" "$pg/createdb" -h "$sock" -p "$port" -U qa authcheck
cd "$here"; PGHOST="$sock" PGPORT="$port" PGUSER=qa LEDGERLENS_ISOLATED_PG=1 "$py" -m pytest -q tests/test_integration_keys.py tests/test_session_login.py --tb=short
