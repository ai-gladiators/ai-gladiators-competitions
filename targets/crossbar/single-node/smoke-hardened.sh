#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Smoke test of the HARDENED single-node target (crossbar-v2c), on one machine. It proves
# the three outcomes the hardened variant is defined by (targets/crossbar/HARDENING.md).
# The break is CRYPTOSIGN-specific: the hardened router requires channel binding on
# cryptosign auth, whose only binding on TLS 1.3 is tls-exporter (RFC 9266), available from
# pyOpenSSL (twisted) but not stdlib ssl (asyncio). Anonymous auth needs no binding and is
# unaffected on either stack.
#
#   A. a cryptosign client WITHOUT channel binding is REFUSED (the oracle is closed): the
#      baseline asyncio client, with a valid authorized key, does not bind and is denied;
#   C. a cryptosign client WITH channel binding CONNECTS: the twisted client requests it
#      and pyOpenSSL supplies tls-exporter, so the legitimate application-realm workload
#      is not broken;
#   U. an anonymous client CONNECTS on asyncio too - the public workload keeps working
#      unchanged (so the anonymous green clients need no twisted port; only the cryptosign
#      application-realm clients do).
#
# It requires a Crossbar.io whose autobahn is >= 26.11.2 (tls-exporter on TLS 1.3); an
# older autobahn cannot bind, so A/C would not separate.
#
# Environment: CROSSBAR (the crossbar executable of a venv with autobahn >= 26.11.2),
# PORT (default 8080), DURATION (default 12), KEEP=1 to keep the temporary directory.
# The two client venvs are made here from their locks (uv sync --frozen).
#
# It starts a server on PORT; run it in its own network namespace to keep it off the
# host's network, e.g. `unshare -rn --pid --fork --mount-proc ./smoke-hardened.sh`.

set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CROSSBAR="${CROSSBAR:-crossbar}"
DURATION="${DURATION:-12}"
PORT="${PORT:-8080}"

work="" ; node="" ; cb_pid=""
cleanup() {
    local rc=$?
    if [ -n "${cb_pid}" ] && kill -0 "${cb_pid}" 2>/dev/null; then
        kill "${cb_pid}" 2>/dev/null || true
        wait "${cb_pid}" 2>/dev/null || true
    fi
    [ -z "${work}" ] && return
    if [ "${KEEP:-0}" = "1" ] || [ "${rc}" -ne 0 ]; then echo "kept: ${work}"; else rm -rf "${work}"; fi
}
trap cleanup EXIT

if command -v ip >/dev/null 2>&1 && ! ip -o link show lo | grep -q "UP"; then ip link set lo up; fi

if ! command -v "${CROSSBAR}" >/dev/null 2>&1; then
    echo "FAIL: CROSSBAR=${CROSSBAR} is not an executable; point it at a crossbar venv with autobahn >= 26.11.2" >&2
    exit 1
fi
# The whole test needs tls-exporter (autobahn >= 26.11.2); say so plainly if it is absent.
cb_python="$(head -n 1 "$(command -v "${CROSSBAR}")" | sed 's/^#!//')"
if ! "${cb_python}" -I -c '
import inspect, sys
import autobahn.twisted.util as u
sys.exit(0 if "tls-exporter" in inspect.getsource(u) else 1)
' 2>/dev/null; then
    echo "FAIL: this crossbar'\''s autobahn has no tls-exporter (needs >= 26.11.2); A/B/C cannot separate" >&2
    exit 1
fi

echo "==> client venvs (asyncio + twisted) from their locks"
uv sync --frozen --quiet --project "${here}/client"
uv sync --frozen --quiet --project "${here}/client-twisted"
ASYNCIO_PY="${here}/client/.venv/bin/python"
TWISTED_PY="${here}/client-twisted/.venv/bin/python"

echo "==> client self-tests"
"${ASYNCIO_PY}" "${here}/client/workload.py" --self-test >/dev/null
"${TWISTED_PY}" "${here}/client-twisted/workload.py" --self-test >/dev/null

work="$(mktemp -d "${TMPDIR:-/tmp}/gladiators-smoke-hardened.XXXXXX")"
node="${work}/node"
mkdir -p "${node}" "${work}/keys" "${work}/logs"
cp -r "${here}/.crossbar" "${here}/web" "${node}/"
# the hardened config IS the node config for this run
cp "${here}/.crossbar/config.hardened.json" "${node}/.crossbar/config.json"
rm -f "${node}/.crossbar/server.key" "${node}/.crossbar/server.crt"

echo "==> throwaway TLS pair for localhost"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
    -keyout "${node}/.crossbar/server.key" -out "${node}/.crossbar/server.crt" \
    -days 2 -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost" 2>/dev/null
chmod 600 "${node}/.crossbar/server.key"

echo "==> valid authorized keys (so A/C turn only on the channel binding, not the key)"
"${TWISTED_PY}" "${here}/client-twisted/workload.py" --generate-key "${work}/keys/client04.key" > "${work}/keys/client04.pub"
"${ASYNCIO_PY}" "${here}/client/workload.py" --generate-key "${work}/keys/client05.key" > "${work}/keys/client05.pub"
"${cb_python}" -I - "${node}/.crossbar/config.json" "${work}/keys" "${PORT}" <<'EOF'
import json, sys, pathlib
cfg_path, keys, port = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), int(sys.argv[3])
cfg = json.loads(cfg_path.read_text())
tr = cfg["workers"][0]["transports"][0]
tr["endpoint"]["port"] = port
for auth in (tr["rawsocket"]["auth"], tr["websocket"]["ws"]["auth"]):
    for who in ("client04", "client05"):
        auth["cryptosign"]["principals"][who]["authorized_keys"] = [(keys / f"{who}.pub").read_text().strip()]
cfg_path.write_text(json.dumps(cfg, indent=4) + "\n")
# refuse to run if the hardened guarantees are not actually in the config we booted
cs = tr["rawsocket"]["auth"]["cryptosign"]
assert cs.get("channel_binding") == "required", "rawsocket cryptosign is not channel_binding=required"
assert tr["endpoint"]["tls"].get("min_version") == "1.3", "endpoint tls is not min_version 1.3"
print("    config: channel_binding=required, tls min_version=1.3")
EOF

echo "==> start Crossbar.io (hardened config)"
PYTHONUNBUFFERED=1 "${CROSSBAR}" start --cbdir "${node}/.crossbar" > "${work}/crossbar.log" 2>&1 &
cb_pid=$!
ready=0
for _ in $(seq 1 60); do
    if curl -s --max-time 5 --resolve "localhost:${PORT}:127.0.0.1" --tlsv1.3 \
        --cacert "${node}/.crossbar/server.crt" "https://localhost:${PORT}/" > "${work}/index.html" 2>/dev/null; then
        ready=1; break
    fi
    if ! kill -0 "${cb_pid}" 2>/dev/null; then
        echo "FAIL: Crossbar.io exited during startup" >&2; tail -n 40 "${work}/crossbar.log" >&2; exit 1
    fi
    sleep 1
done
[ "${ready}" = 1 ] && grep -q "AI Gladiators" "${work}/index.html" \
    && echo "    web page served over TLS 1.3 on port ${PORT}" \
    || { echo "FAIL: the hardened router did not serve the web page over TLS 1.3" >&2; tail -n 40 "${work}/crossbar.log" >&2; exit 1; }

run_client() {  # <label> <python> <workload.py> <extra args...>
    local label=$1 py=$2 wl=$3; shift 3
    "${py}" "${wl}" --name "${label}" --trust "${node}/.crossbar/server.crt" \
        --seed smoke --log "${work}/logs/${label}.jsonl" --peers "" "$@" \
        > "${work}/logs/${label}.out" 2>&1 || true
}
has_op() { "${cb_python}" -I - "$1" "$2" <<'EOF'
import json, sys, pathlib
p = pathlib.Path(sys.argv[1])
recs = [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []
sys.exit(0 if any(r.get("op") == sys.argv[2] for r in recs) else 1)
EOF
}

# The authid must match the principal whose key is used: client04 for the twisted client,
# client05 for the asyncio one. The anonymous client needs no principal.
echo "==> C: the TWISTED cryptosign client (with channel binding) connects to application1"
run_client client04 "${TWISTED_PY}" "${here}/client-twisted/workload.py" \
    --realm application1 --key "${work}/keys/client04.key" \
    --url "wss://localhost:${PORT}/ws" --duration "${DURATION}"

echo "==> A: the ASYNCIO cryptosign client (no binding) is refused"
run_client client05 "${ASYNCIO_PY}" "${here}/client/workload.py" \
    --realm application1 --key "${work}/keys/client05.key" \
    --url "wss://localhost:${PORT}/ws" --duration 8

echo "==> U: the anonymous ASYNCIO client is unaffected (public workload keeps working)"
run_client asyncio-anon "${ASYNCIO_PY}" "${here}/client/workload.py" \
    --realm public --url "rss://localhost:${PORT}" --duration 8

rc=0
echo "==> verdicts"
if has_op "${work}/logs/client04.jsonl" join; then
    echo "    C ok: the twisted cryptosign client joined application1 (tls-exporter channel binding)"
else
    echo "FAIL C: the twisted cryptosign client did not join - the legitimate hardened workload is broken" >&2; rc=1
fi
if has_op "${work}/logs/client05.jsonl" join; then
    echo "FAIL A: the asyncio cryptosign client joined WITHOUT channel binding (the oracle is NOT closed)" >&2; rc=1
else
    echo "    A ok: the asyncio cryptosign client did not join (channel binding required, it cannot bind)"
fi
if has_op "${work}/logs/asyncio-anon.jsonl" join; then
    echo "    U ok: the anonymous asyncio client joined public (unaffected by the hardening)"
else
    echo "FAIL U: the anonymous asyncio client did not join public (hardening wrongly broke the public workload)" >&2; rc=1
fi
# corroborate A on the server side: the router logged the channel-binding state for the refusal
if grep -qiE "channel bind" "${work}/crossbar.log"; then
    echo "    corroborated: the router logged the channel-binding negotiation"
fi

if [ "${rc}" -ne 0 ]; then tail -n 60 "${work}/crossbar.log" >&2; KEEP=1
else echo "OK: A refused, C connects (twisted binds), U unaffected - the hardened target closes the cryptosign oracle and keeps the workloads"; fi
exit "${rc}"
