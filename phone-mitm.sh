#!/usr/bin/env bash
# Route a USB-connected Android phone through local mitmproxy (adb reverse).
#
# Usage:
#   ./phone-mitm.sh setup     # start proxy if needed, reverse ports, set proxy, push CA
#   ./phone-mitm.sh status
#   ./phone-mitm.sh clear     # remove device proxy + reverse
#   ./phone-mitm.sh launch    # start DDX Fitness
#
# Phone: unlock, enable USB debugging, tap Allow when prompted.
# mitmweb: http://127.0.0.1:8081
# After setup: open http://mitm.it on the phone (via browser) OR install the
# pushed CA from the phone's Download folder (user CA). Many apps need a
# system CA / Magisk for HTTPS decryption.

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_ID="fitness.ddx.ddx_fitness"
ROOT="${PHONE_MITM_DIR:-$SCRIPT_DIR/ddx-netlab-phone}"
CERT="$ROOT/certs/mitmproxy-ca-cert.pem"
PROXY_NAME="${PHONE_PROXY_NAME:-ddx-phone-proxy}"
MITM_IMAGE="${MITM_IMAGE:-mitmproxy/mitmproxy:latest}"
SERIAL="${ANDROID_SERIAL:-}"

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\n\033[1;33mWARNING: %s\033[0m\n' "$*" >&2; }
die() { echo "ERROR: $*" >&2; exit 1; }

pick_serial() {
  if [[ -n "$SERIAL" ]]; then
    adb -s "$SERIAL" get-state >/dev/null 2>&1 || die "Device $SERIAL not ready (authorize USB debugging?)"
    return
  fi
  local line state
  line="$(adb devices | awk 'NR>1 && $2=="device" && $1 !~ /^emulator/ && $1 !~ /:5555$/ {print $1; exit}')"
  [[ -n "$line" ]] || die "No authorized USB device. Unlock phone → Allow USB debugging, then retry."
  SERIAL="$line"
}

ensure_proxy() {
  mkdir -p "$ROOT/captures" "$ROOT/certs" "$ROOT/mitmproxy"
  chmod 755 "$ROOT/mitmproxy" "$ROOT/captures" 2>/dev/null || true
  if [[ ! -s "$ROOT/mitmproxy/api_logger.py" && -s "$SCRIPT_DIR/ddx-netlab/mitmproxy/api_logger.py" ]]; then
    cp "$SCRIPT_DIR/ddx-netlab/mitmproxy/api_logger.py" "$ROOT/mitmproxy/api_logger.py"
  fi
  if [[ ! -s "$ROOT/mitmproxy/api_logger.py" ]]; then
    # minimal logger if netlab addon missing
    cat > "$ROOT/mitmproxy/api_logger.py" <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
from mitmproxy import http
OUT = Path("/captures/api.jsonl")
class ApiLogger:
    def response(self, flow: http.HTTPFlow):
        req, resp = flow.request, flow.response
        row = {
            "time": datetime.now(timezone.utc).isoformat(),
            "method": req.method,
            "url": req.pretty_url,
            "host": req.host,
            "path": req.path.split("?")[0],
            "status": resp.status_code if resp else None,
        }
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with OUT.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
addons = [ApiLogger()]
PY
  fi
  chmod 644 "$ROOT/mitmproxy/api_logger.py"

  if docker inspect "$PROXY_NAME" >/dev/null 2>&1 && \
     [[ "$(docker inspect -f '{{.State.Running}}' "$PROXY_NAME")" == "true" ]]; then
    :
  else
    log "Starting mitmproxy ($PROXY_NAME)"
    docker rm -f "$PROXY_NAME" >/dev/null 2>&1 || true
    docker volume create ddx-netlab-mitm-ca >/dev/null
    local session="phone-$(date +%Y%m%d-%H%M%S)"
    echo "$session" > "$ROOT/session.txt"
    docker run -d --name "$PROXY_NAME" --user 0:0 \
      -p 127.0.0.1:8080:8080 -p 127.0.0.1:8081:8081 \
      -v ddx-netlab-mitm-ca:/home/mitmproxy/.mitmproxy \
      -v "$ROOT/captures:/captures" \
      -v "$ROOT/mitmproxy:/addons:ro" \
      "$MITM_IMAGE" \
      mitmweb --set confdir=/home/mitmproxy/.mitmproxy \
        --listen-host 0.0.0.0 --listen-port 8080 \
        --web-host 0.0.0.0 --web-port 8081 \
        -w "/captures/${session}.mitm" \
        -s /addons/api_logger.py >/dev/null
    sleep 2
  fi
  docker exec "$PROXY_NAME" test -s /home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem ||
    die "mitmproxy CA missing"
  docker cp "$PROXY_NAME:/home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem" "$CERT"
}

setup() {
  need() { command -v "$1" >/dev/null 2>&1 || die "Missing: $1"; }
  need adb
  need docker
  ensure_proxy
  pick_serial
  log "Device $SERIAL"

  adb -s "$SERIAL" shell pm path "$APP_ID" >/dev/null 2>&1 ||
    warn "$APP_ID not installed on device"

  log "adb reverse tcp:8080 → host mitm"
  adb -s "$SERIAL" reverse --remove-all 2>/dev/null || true
  adb -s "$SERIAL" reverse tcp:8080 tcp:8080
  adb -s "$SERIAL" reverse tcp:8081 tcp:8081

  local proxy_ok=0
  log "Global HTTP proxy → 127.0.0.1:8080 (via adb reverse)"
  _proxy_err="$(mktemp)"
  if adb -s "$SERIAL" shell settings put global http_proxy 127.0.0.1:8080 2>"$_proxy_err"; then
    proxy_ok=1
  else
    warn "ADB cannot write global http_proxy (WRITE_SECURE_SETTINGS denied).
On Xiaomi/Redmi/HyperOS enable BOTH:
  Settings → Additional settings → Developer options
    • USB debugging
    • USB debugging (Security settings)   ← required for settings put
Then unplug/replug USB and re-run: $0 setup

Until then, set proxy manually on Wi‑Fi:
  Host 127.0.0.1   Port 8080
  (adb reverse already maps that to the PC mitm)"
    adb -s "$SERIAL" shell am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS >/dev/null 2>&1 || true
    adb -s "$SERIAL" shell am start -a android.settings.WIFI_SETTINGS >/dev/null 2>&1 || true
  fi
  rm -f "$_proxy_err"

  log "Push CA to /sdcard/Download/mitmproxy-ca-cert.pem"
  adb -s "$SERIAL" push "$CERT" /sdcard/Download/mitmproxy-ca-cert.pem >/dev/null

  # Best-effort: open cert installer (OEM UIs differ; user may need to confirm)
  adb -s "$SERIAL" shell am start -a android.intent.action.VIEW \
    -d file:///sdcard/Download/mitmproxy-ca-cert.pem \
    -t application/x-x509-ca-cert >/dev/null 2>&1 || true
  adb -s "$SERIAL" shell am start -a android.settings.SECURITY_SETTINGS >/dev/null 2>&1 || true

  cat <<EOF

Phone mitm reverse is up$([ "$proxy_ok" -eq 1 ] && echo " (global proxy set)" || echo " (set Wi‑Fi proxy manually — see WARNING above)").

  Device:   $SERIAL
  Proxy:    127.0.0.1:8080  (adb reverse → PC)
  mitmweb:  http://127.0.0.1:8081
  Captures: $ROOT/captures/
  CA file:  /sdcard/Download/mitmproxy-ca-cert.pem

Still on the phone:
  1) Xiaomi: turn ON "USB debugging (Security settings)", then re-run setup
     OR set Wi‑Fi proxy Host=127.0.0.1 Port=8080
  2) Install CA: Security → Install a certificate → CA certificate
     → mitmproxy-ca-cert.pem from the phone Download folder

Then open DDX. Watch mitmweb / api.jsonl.

Clear when done:  $0 clear
EOF
}

status() {
  ensure_proxy 2>/dev/null || true
  pick_serial 2>/dev/null || SERIAL="(none)"
  echo "SERIAL=$SERIAL"
  docker ps --filter "name=$PROXY_NAME" --format 'proxy: {{.Names}} {{.Status}} {{.Ports}}'
  if [[ "$SERIAL" != "(none)" ]]; then
    echo "reverse:"
    adb -s "$SERIAL" reverse --list 2>/dev/null || true
    echo "http_proxy=$(adb -s "$SERIAL" shell settings get global http_proxy 2>/dev/null | tr -d '\r')"
    adb -s "$SERIAL" shell pm path "$APP_ID" 2>/dev/null | tr -d '\r' || echo "app: not installed"
  fi
  echo "mitmweb: http://127.0.0.1:8081"
  echo "captures: $ROOT/captures"
}

clear_phone() {
  pick_serial
  log "Clearing proxy + reverse on $SERIAL"
  adb -s "$SERIAL" shell settings delete global http_proxy >/dev/null 2>&1 || true
  adb -s "$SERIAL" reverse --remove-all 2>/dev/null || true
  log "Done. (mitm container left running; docker rm -f $PROXY_NAME to stop)"
}

launch() {
  pick_serial
  adb -s "$SERIAL" shell monkey -p "$APP_ID" -c android.intent.category.LAUNCHER 1 >/dev/null
  log "Launched $APP_ID"
}

case "${1:-setup}" in
  setup) setup ;;
  status) status ;;
  clear|stop) clear_phone ;;
  launch) launch ;;
  *) echo "Usage: $0 setup|status|clear|launch" >&2; exit 2 ;;
esac
