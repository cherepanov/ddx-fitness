#!/usr/bin/env bash
# DDX Fitness API traffic lab for Ubuntu/Debian.
#
# Usage:
#   sudo ./ddx-netlab.sh start
#   sudo ./ddx-netlab.sh status
#   sudo ./ddx-netlab.sh launch
#   sudo ./ddx-netlab.sh connect   # install/check scrcpy, connect ADB, open app window
#   sudo ./ddx-netlab.sh export
#   sudo ./ddx-netlab.sh stop
#   sudo ./ddx-netlab.sh reset
#
# Optional:
#   NETLAB_DIR=./ddx-netlab   # override lab data dir (default: <repo>/ddx-netlab)
#   SESSION=ddx-test-01
#   APK_URL='https://...'
#
# Security: run this in a dedicated Linux VM. Redroid needs privileged access
# and Binder devices. Captures can contain credentials and personal data.

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_ID="fitness.ddx.ddx_fitness"
APK_PAGE="https://apkpure.net/ddx-fitness/fitness.ddx.ddx_fitness/download"
# APKPure download endpoints are dynamic. "latest" follows the current listing;
# if direct download fails, the script asks for a manually downloaded XAPK.
APK_VERSION="${APK_VERSION:-latest}"
APK_URL="${APK_URL:-https://d.apkpure.net/b/XAPK/${APP_ID}?version=${APK_VERSION}}"

# DDX XAPK is arm64-only. Redroid 11+ ships libndk_translation so install-multiple
# can succeed on x86_64 hosts. Android 10 (x86 only) → INSTALL_FAILED_NO_MATCHING_ABIS.
# Override REDROID_IMAGE if you have tested another.
REDROID_IMAGE="${REDROID_IMAGE:-redroid/redroid:11.0.0-latest}"
MITM_IMAGE="${MITM_IMAGE:-mitmproxy/mitmproxy:latest}"

ROOT="${NETLAB_DIR:-$SCRIPT_DIR/ddx-netlab}"
APK_DIR="$ROOT/apk"
EXTRACT_DIR="$ROOT/extracted"
CAPTURE_DIR="$ROOT/captures"
CERT_DIR="$ROOT/certs"
DATA_DIR="$ROOT/android-data"
ADDON_DIR="$ROOT/mitmproxy"
SESSION="${SESSION:-ddx-$(date +%Y%m%d-%H%M%S)}"

ANDROID_NAME="ddx-netlab-android"
PROXY_NAME="ddx-netlab-proxy"
INTERNAL_NET="ddx-netlab-internal"
EGRESS_NET="ddx-netlab-egress"
ADB_SERIAL="127.0.0.1:5555"

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\n\033[1;33mWARNING: %s\033[0m\n' "$*" >&2; }
die() { echo "ERROR: $*" >&2; exit 1; }
need_root() { [[ ${EUID:-$(id -u)} -eq 0 ]] || die "Run with sudo: sudo $0 $*"; }
need() { command -v "$1" >/dev/null 2>&1 || die "Missing command: $1"; }

# Docker --internal networks do not publish -p ports to the host. ADB must use
# the container's bridge IP on INTERNAL_NET (host can still reach it).
resolve_adb_serial() {
  local ip=""
  if docker inspect "$ANDROID_NAME" >/dev/null 2>&1; then
    ip="$(docker inspect -f "{{(index .NetworkSettings.Networks \"$INTERNAL_NET\").IPAddress}}" "$ANDROID_NAME" 2>/dev/null || true)"
  fi
  if [[ -n "$ip" ]]; then
    ADB_SERIAL="${ip}:5555"
  else
    ADB_SERIAL="127.0.0.1:5555"
  fi
}

make_dirs() {
  # Certs/APK private. ADDON_DIR + CAPTURE_DIR must be usable by the mitmproxy
  # image user (entrypoint gosu's to the CA volume owner, often uid 1000).
  install -d -m 700 "$ROOT" "$APK_DIR" "$EXTRACT_DIR" "$CERT_DIR" "$DATA_DIR"
  install -d -m 755 "$ADDON_DIR"
  install -d -m 777 "$CAPTURE_DIR"  # ponytail: mitm uid≠root; tighten with chown to CA volume uid if needed
}

binder_ready() {
  [[ -e /dev/binder || -e /dev/binderfs/binder || -e /dev/binderfs/binder1 ]]
}

# Redroid needs host Binder IPC. Without it the container exits ~immediately (129)
# with empty logs; ADB then times out waiting for sys.boot_completed.
ensure_binder() {
  binder_ready && return 0

  modprobe binder_linux devices="binder,hwbinder,vndbinder" 2>/dev/null || true
  modprobe ashmem_linux 2>/dev/null || true
  binder_ready && return 0

  if grep -qw binder /proc/filesystems; then
    mkdir -p /dev/binderfs
    mountpoint -q /dev/binderfs 2>/dev/null || mount -t binder binder /dev/binderfs 2>/dev/null || true
    binder_ready && return 0
  fi

  local -a alts=()
  local ko ver
  for ko in /lib/modules/*/kernel/drivers/android/binder_linux.ko \
            /lib/modules/*/kernel/drivers/android/binder_linux.ko.*; do
    [[ -e "$ko" ]] || continue
    ver="${ko#/lib/modules/}"
    ver="${ver%%/*}"
    [[ "$ver" == "$(uname -r)" ]] && continue
    alts+=("$ver")
  done

  local msg
  msg="Android Binder IPC is unavailable on kernel $(uname -r).
Redroid cannot boot without it (container exits immediately with code 129, empty logs)."
  if ((${#alts[@]} > 0)); then
    msg+="
Installed kernel(s) that ship binder_linux: ${alts[*]}
Reboot into one of those (GRUB → Advanced options), then:
  sudo modprobe binder_linux devices=\"binder,hwbinder,vndbinder\"
  sudo $0 start"
  else
    msg+="
Install/boot a kernel with CONFIG_ANDROID_BINDER_IPC=m (Ubuntu: linux-modules-extra-\$(uname -r)
on a stock generic kernel), or run this lab in a VM whose kernel has Binder/BinderFS."
  fi
  die "$msg"
}

install_host() {
  need_root
  log "Installing host dependencies"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y docker.io adb scrcpy curl ca-certificates openssl unzip python3
  systemctl enable --now docker
  ensure_binder
  docker version >/dev/null
  adb version >/dev/null
}

write_addon() {
  cat > "$ADDON_DIR/api_logger.py" <<'PY'
import json, re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from mitmproxy import http

OUT = Path("/captures/api.jsonl")
SENSITIVE = re.compile(r"authorization|cookie|token|password|secret|api[-_]?key", re.I)

def clean_url(url):
    p = urlsplit(url)
    q = [(k, "[REDACTED]" if SENSITIVE.search(k) else v)
         for k, v in parse_qsl(p.query, keep_blank_values=True)]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), p.fragment))

def clean_headers(headers):
    return {k: ("[REDACTED]" if SENSITIVE.search(k) else v)
            for k, v in headers.items()}

class ApiLogger:
    def response(self, flow: http.HTTPFlow):
        req, resp = flow.request, flow.response
        row = {
            "time": datetime.now(timezone.utc).isoformat(),
            "method": req.method,
            "url": clean_url(req.pretty_url),
            "host": req.host,
            "path": req.path.split("?")[0],
            "request_headers": clean_headers(req.headers),
            "request_bytes": len(req.raw_content or b""),
            "status": resp.status_code if resp else None,
            "response_headers": clean_headers(resp.headers) if resp else {},
            "response_bytes": len(resp.raw_content or b"") if resp else 0,
            "content_type": resp.headers.get("content-type", "") if resp else "",
        }
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with OUT.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

addons = [ApiLogger()]
PY
  chmod 755 "$ADDON_DIR"
  chmod 644 "$ADDON_DIR/api_logger.py"
}

setup_networks() {
  docker network inspect "$INTERNAL_NET" >/dev/null 2>&1 ||
    docker network create --internal "$INTERNAL_NET" >/dev/null
  docker network inspect "$EGRESS_NET" >/dev/null 2>&1 ||
    docker network create "$EGRESS_NET" >/dev/null
}

download_xapk() {
  make_dirs
  local xapk="$APK_DIR/ddx-fitness-${APK_VERSION}.xapk"
  if [[ ! -s "$xapk" ]]; then
    log "Downloading XAPK from APKPure"
    if ! curl -fL --retry 2 --connect-timeout 20 --max-time 900 \
      -A 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36' \
      "$APK_URL" -o "$xapk"; then
      rm -f "$xapk"
      warn "Automatic APKPure download did not work; open this page and download the XAPK manually:"
      echo "  $APK_PAGE"
      echo "Place the downloaded .xapk file here:"
      echo "  $xapk"
      read -r -p "Press Enter after placing the XAPK here (Ctrl-C to abort): "
    fi
  fi

  [[ -s "$xapk" ]] || die "XAPK not found: $xapk"
  unzip -tq "$xapk" >/dev/null || die "File is not a valid XAPK archive: $xapk"

  rm -rf "$EXTRACT_DIR"
  mkdir -p "$EXTRACT_DIR"
  unzip -q "$xapk" -d "$EXTRACT_DIR"

  mapfile -t apks < <(find "$EXTRACT_DIR" -type f -iname '*.apk' | sort)
  ((${#apks[@]} > 0)) || die "No APK files found inside XAPK."
  log "Found ${#apks[@]} APK file(s)"
  printf '  %s\n' "${apks[@]}"

  # Do not silently trust a third-party APK hash that may have changed.
  # Record a local checksum for reproducibility; verify publisher/signature separately.
  sha256sum "$xapk" | tee "$APK_DIR/$(basename "$xapk").sha256"
}

start_proxy() {
  log "Starting mitmproxy"
  [[ -s "$ADDON_DIR/api_logger.py" ]] || die "Missing mitmproxy addon: $ADDON_DIR/api_logger.py"
  docker rm -f "$PROXY_NAME" >/dev/null 2>&1 || true
  docker volume create ddx-netlab-mitm-ca >/dev/null
  docker pull "$MITM_IMAGE"

  # Attach egress (non-internal) first so -p publishes on the host; then join
  # the internal net so Android can reach this container by name.
  docker run -d --name "$PROXY_NAME" --user 0:0 \
    --network "$EGRESS_NET" \
    -p 127.0.0.1:8080:8080 -p 127.0.0.1:8081:8081 \
    -v ddx-netlab-mitm-ca:/home/mitmproxy/.mitmproxy \
    -v "$CAPTURE_DIR:/captures" \
    -v "$ADDON_DIR:/addons:ro" \
    "$MITM_IMAGE" \
    mitmweb --set confdir=/home/mitmproxy/.mitmproxy \
      --listen-host 0.0.0.0 --listen-port 8080 \
      --web-host 0.0.0.0 --web-port 8081 \
      -w "/captures/${SESSION}.mitm" \
      -s /addons/api_logger.py >/dev/null

  docker network connect "$INTERNAL_NET" "$PROXY_NAME"
  for _ in $(seq 1 60); do
    docker exec "$PROXY_NAME" test -s /home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem 2>/dev/null && break
    sleep 1
  done
  docker exec "$PROXY_NAME" test -s /home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem ||
    die "mitmproxy did not generate its CA certificate."
  docker cp "$PROXY_NAME:/home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem" "$CERT_DIR/mitmproxy-ca-cert.pem"
}

start_android() {
  log "Starting Redroid"
  docker rm -f "$ANDROID_NAME" >/dev/null 2>&1 || true
  docker pull "$REDROID_IMAGE"
  # No host -p: INTERNAL_NET is --internal, so published ports never bind.
  # ADB uses the container IP (see resolve_adb_serial).
  docker run -d --name "$ANDROID_NAME" --privileged \
    --network "$INTERNAL_NET" \
    --memory 6g \
    -v "$DATA_DIR:/data" \
    "$REDROID_IMAGE" \
    androidboot.redroid_width=1080 \
    androidboot.redroid_height=1920 \
    androidboot.redroid_dpi=420 >/dev/null

  resolve_adb_serial
  adb start-server >/dev/null
  for _ in $(seq 1 120); do
    adb connect "$ADB_SERIAL" >/dev/null 2>&1 || true
    [[ "$(adb -s "$ADB_SERIAL" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == "1" ]] && break
    sleep 2
  done
  if [[ "$(adb -s "$ADB_SERIAL" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" != "1" ]]; then
    local inside=""
    inside="$(docker exec "$ANDROID_NAME" getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
    if [[ "$inside" == "1" ]]; then
      die "Android is up but ADB cannot reach $ADB_SERIAL. Inspect: docker inspect $ANDROID_NAME"
    fi
    die "Android boot timed out. Inspect: docker logs $ANDROID_NAME"
  fi

  adb -s "$ADB_SERIAL" root >/dev/null 2>&1 || true
  sleep 2
  adb -s "$ADB_SERIAL" shell settings put global http_proxy "$PROXY_NAME:8080"
  log "Android booted; proxy configured (ADB $ADB_SERIAL)"
  adb -s "$ADB_SERIAL" shell getprop ro.build.version.release | tr -d '\r' | sed 's/^/Android: /'
  adb -s "$ADB_SERIAL" shell getprop ro.product.cpu.abilist | tr -d '\r' | sed 's/^/ABIs: /'
}

install_ca_best_effort() {
  log "Attempting system CA installation"
  local cert="$CERT_DIR/mitmproxy-ca-cert.pem"
  local hash
  hash="$(openssl x509 -inform PEM -subject_hash_old -in "$cert" | head -1)"
  cp "$cert" "$CERT_DIR/${hash}.0"
  chmod 644 "$CERT_DIR/${hash}.0"

  adb -s "$ADB_SERIAL" root >/dev/null 2>&1 || true
  sleep 2
  if adb -s "$ADB_SERIAL" remount >/dev/null 2>&1 &&
     adb -s "$ADB_SERIAL" push "$CERT_DIR/${hash}.0" "/system/etc/security/cacerts/${hash}.0" >/dev/null 2>&1; then
    adb -s "$ADB_SERIAL" shell chmod 644 "/system/etc/security/cacerts/${hash}.0" || true
    adb -s "$ADB_SERIAL" reboot
    adb -s "$ADB_SERIAL" wait-for-device
    for _ in $(seq 1 90); do
      [[ "$(adb -s "$ADB_SERIAL" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == "1" ]] && break
      sleep 2
    done
    adb -s "$ADB_SERIAL" shell settings put global http_proxy "$PROXY_NAME:8080"
    log "CA copied into legacy system trust path; verify app HTTPS traffic."
  else
    warn "Could not install CA in system trust store. Android build may use a read-only Conscrypt APEX. HTTPS payload decryption may require a build-specific trust-store method or an authorized test build."
  fi
}

install_xapk() {
  log "Installing XAPK split APK set"
  mapfile -t apks < <(find "$EXTRACT_DIR" -type f -iname '*.apk' | sort)
  local abilist bridge
  abilist="$(adb -s "$ADB_SERIAL" shell getprop ro.product.cpu.abilist 2>/dev/null | tr -d '\r')"
  bridge="$(adb -s "$ADB_SERIAL" shell getprop ro.dalvik.vm.native.bridge 2>/dev/null | tr -d '\r')"
  if [[ "$abilist" != *arm* ]] && [[ "$bridge" == "0" || -z "$bridge" ]]; then
    die "Device ABIs are [$abilist] with no native bridge; DDX XAPK needs arm64.
Use Redroid 11+ (default): sudo REDROID_IMAGE=redroid/redroid:11.0.0-latest $0 start
Current image: $REDROID_IMAGE"
  fi

  if ! adb -s "$ADB_SERIAL" install-multiple -r "${apks[@]}"; then
    die "APK split installation failed (ABIs=[$abilist] bridge=[$bridge]).
arm64 XAPK on plain x86 Redroid 10 → INSTALL_FAILED_NO_MATCHING_ABIS.
Fix: sudo $0 stop && sudo REDROID_IMAGE=redroid/redroid:11.0.0-latest $0 start"
  fi

  while IFS= read -r -d '' obb; do
    adb -s "$ADB_SERIAL" shell mkdir -p "/sdcard/Android/obb/$APP_ID"
    adb -s "$ADB_SERIAL" push "$obb" "/sdcard/Android/obb/$APP_ID/" >/dev/null
  done < <(find "$EXTRACT_DIR" -type f -iname '*.obb' -print0)

  adb -s "$ADB_SERIAL" shell monkey -p "$APP_ID" 1 >/dev/null ||
    warn "Launch via monkey failed (Flutter often SIGILL under ARM translation). App may still be installed; use connect/logcat."
  log "DDX Fitness install finished"
}

start_all() {
  need_root
  install_host
  make_dirs
  write_addon
  download_xapk
  setup_networks
  start_proxy
  start_android
  install_ca_best_effort
  install_xapk

  cat <<EOF

DDX Fitness lab is running.

App package:       $APP_ID
ADB:               adb connect $ADB_SERIAL
mitmweb:           http://127.0.0.1:8081
Proxy:             127.0.0.1:8080
Capture directory: $CAPTURE_DIR
Session:           $SESSION

Capture files:
  $CAPTURE_DIR/$SESSION.mitm
  $CAPTURE_DIR/api.jsonl

Export HAR:
  sudo $0 export "$CAPTURE_DIR/$SESSION.mitm"

EOF
}

stop_all() {
  need_root
  adb -s "$ADB_SERIAL" shell settings delete global http_proxy >/dev/null 2>&1 || true
  docker rm -f "$ANDROID_NAME" "$PROXY_NAME" >/dev/null 2>&1 || true
  log "Stopped containers. Android data and captures preserved."
}

reset_all() {
  need_root
  stop_all
  rm -rf "$DATA_DIR"/*
  docker network rm "$INTERNAL_NET" "$EGRESS_NET" >/dev/null 2>&1 || true
  log "Android data erased. APK and captures preserved."
}

export_har() {
  need_root
  local input="${1:-}"
  if [[ -z "$input" ]]; then
    input="$(find "$CAPTURE_DIR" -maxdepth 1 -type f -name '*.mitm' -printf '%T@ %p\n' | sort -nr | head -1 | cut -d' ' -f2-)"
  fi
  [[ -n "$input" && -f "$input" ]] || die "No MITM capture found."
  local output="${input%.mitm}.har"
  docker run --rm -v "$CAPTURE_DIR:/captures" "$MITM_IMAGE" \
    mitmdump -nr "/captures/$(basename "$input")" \
      --set "hardump=/captures/$(basename "$output")"
  log "HAR written to $output"
}


connect_app() {
  need_root

  log "Checking host requirements for interactive app viewing"
  export DEBIAN_FRONTEND=noninteractive
  local missing=()
  for cmd in adb scrcpy; do
    command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
  done

  if ((${#missing[@]} > 0)); then
    log "Installing missing packages: ${missing[*]}"
    apt-get update
    apt-get install -y adb scrcpy
  fi

  command -v adb >/dev/null 2>&1 || die "ADB is still unavailable after installation."
  command -v scrcpy >/dev/null 2>&1 || die "scrcpy is still unavailable after installation."

  # Ubuntu/Debian scrcpy package ships without the server jar; fetch if missing.
  ensure_scrcpy_server() {
    local dest="/usr/share/scrcpy/scrcpy-server"
    local local_jar="${SUDO_USER:+$(getent passwd "$SUDO_USER" | cut -d: -f6)}/.local/share/scrcpy/scrcpy-server"
    [[ -z "${SUDO_USER:-}" || "$SUDO_USER" == "root" ]] && local_jar=""
    if [[ -s "$dest" ]]; then
      return 0
    fi
    if [[ -n "$local_jar" && -s "$local_jar" ]]; then
      log "Installing scrcpy-server from $local_jar"
      install -d -m 755 /usr/share/scrcpy
      install -m 644 "$local_jar" "$dest"
      return 0
    fi
    if [[ -x /usr/libexec/scrcpy-update-server ]]; then
      log "Downloading scrcpy-server via scrcpy-update-server"
      /usr/libexec/scrcpy-update-server ||
        die "Failed to download scrcpy-server. Check network, then: sudo /usr/libexec/scrcpy-update-server"
    else
      die "scrcpy-server missing at $dest and scrcpy-update-server is unavailable."
    fi
    [[ -s "$dest" ]] || die "scrcpy-server still missing after download: $dest"
  }
  ensure_scrcpy_server

  docker inspect "$ANDROID_NAME" >/dev/null 2>&1 ||
    die "Android container is missing. Start the lab first: sudo $0 start"
  [[ "$(docker inspect -f '{{.State.Running}}' "$ANDROID_NAME")" == "true" ]] ||
    die "Android container is not running. Start it with: sudo $0 start"

  # Run the viewer as the desktop user who invoked sudo, not as root.
  local desktop_user="${SUDO_USER:-}"
  local desktop_home=""
  local desktop_uid=""
  local -a gui_env=()
  if [[ -n "$desktop_user" && "$desktop_user" != "root" ]]; then
    desktop_home="$(getent passwd "$desktop_user" | cut -d: -f6)"
    desktop_uid="$(id -u "$desktop_user")"
    [[ -n "${DISPLAY:-}" ]] && gui_env+=("DISPLAY=$DISPLAY")
    [[ -n "${WAYLAND_DISPLAY:-}" ]] && gui_env+=("WAYLAND_DISPLAY=$WAYLAND_DISPLAY")
    # sudo often drops or invalidates the session runtime dir; restore for the desktop user.
    local runtime_dir="${XDG_RUNTIME_DIR:-}"
    if [[ -z "$runtime_dir" || ! -d "$runtime_dir" || ! -w "$runtime_dir" ]]; then
      runtime_dir="/run/user/$desktop_uid"
    fi
    [[ -d "$runtime_dir" ]] && gui_env+=("XDG_RUNTIME_DIR=$runtime_dir")
    local xauth="${XAUTHORITY:-}"
    if [[ -z "$xauth" || ! -e "$xauth" ]]; then
      if [[ -n "$desktop_home" && -e "$desktop_home/.Xauthority" ]]; then
        xauth="$desktop_home/.Xauthority"
      else
        xauth="$(compgen -G "${runtime_dir}/.mutter-Xwaylandauth.*" 2>/dev/null | head -1 || true)"
      fi
    fi
    [[ -n "$xauth" && -e "$xauth" ]] && gui_env+=("XAUTHORITY=$xauth")
    if [[ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
      gui_env+=("DBUS_SESSION_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS")
    elif [[ -S "${runtime_dir}/bus" ]]; then
      gui_env+=("DBUS_SESSION_BUS_ADDRESS=unix:path=${runtime_dir}/bus")
    fi
    [[ -n "$desktop_home" ]] && gui_env+=("HOME=$desktop_home")
  fi

  resolve_adb_serial
  log "Connecting to Android over ADB ($ADB_SERIAL)"

  # Launch helper: distinguish "not installed" from Flutter crash under ARM translation.
  try_launch_app() {
    local adb_prefix=("$@")
    "${adb_prefix[@]}" shell pm path "$APP_ID" >/dev/null 2>&1 ||
      die "$APP_ID is not installed. Run: sudo $0 start"
    "${adb_prefix[@]}" shell am start -n "$APP_ID/.OtherMainActivity" >/dev/null 2>&1 ||
      "${adb_prefix[@]}" shell monkey -p "$APP_ID" 1 >/dev/null 2>&1 || true
    sleep 2
    if ! "${adb_prefix[@]}" shell pidof "$APP_ID" >/dev/null 2>&1; then
      warn "$APP_ID is installed but exits immediately (often Flutter SIGILL under Redroid ARM translation on x86).
scrcpy will still open the Android screen; use ./ddx CLI for OTP/schedule/book on this host."
      return 1
    fi
    return 0
  }

  if [[ -n "$desktop_user" && "$desktop_user" != "root" ]]; then
    runuser -u "$desktop_user" -- env "${gui_env[@]}" adb start-server >/dev/null
    runuser -u "$desktop_user" -- env "${gui_env[@]}" adb connect "$ADB_SERIAL" || true
    runuser -u "$desktop_user" -- env "${gui_env[@]}" adb -s "$ADB_SERIAL" get-state >/dev/null 2>&1 ||
      die "ADB connection failed. Check container logs: sudo $0 logs"
    try_launch_app runuser -u "$desktop_user" -- env "${gui_env[@]}" adb -s "$ADB_SERIAL" || true
    log "Opening scrcpy as desktop user: $desktop_user"
    # Redroid has no opus encoder; --no-audio avoids demuxer disconnect.
    exec runuser -u "$desktop_user" -- env "${gui_env[@]}" \
      scrcpy -s "$ADB_SERIAL" --no-audio --stay-awake
  else
    [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]] ||
      die "No graphical session detected. Run this command from your desktop terminal (not a headless SSH session)."
    adb start-server >/dev/null
    adb connect "$ADB_SERIAL" >/dev/null 2>&1 || true
    adb -s "$ADB_SERIAL" get-state >/dev/null 2>&1 ||
      die "ADB connection failed. Check container logs: sudo $0 logs"
    try_launch_app adb -s "$ADB_SERIAL" || true
    log "Opening scrcpy"
    exec scrcpy -s "$ADB_SERIAL" --no-audio --stay-awake
  fi
}

status() {
  resolve_adb_serial
  docker ps --filter "name=$ANDROID_NAME" --filter "name=$PROXY_NAME"
  adb connect "$ADB_SERIAL" >/dev/null 2>&1 || true
  adb devices -l
  echo "ADB: $ADB_SERIAL"
  echo "mitmweb: http://127.0.0.1:8081"
  if binder_ready; then
    echo "binder: ready"
  elif grep -qw binder /proc/filesystems 2>/dev/null; then
    echo "binder: filesystem present, device nodes missing (try: sudo modprobe binder_linux devices=\"binder,hwbinder,vndbinder\")"
  else
    echo "binder: unavailable on kernel $(uname -r) — Redroid will not boot"
  fi
}

show_help() {
  cat <<EOF
DDX Fitness network inspection lab

Usage:
  sudo $0 <command>

Commands:
  help, -h, --help   Show this help and exit.
  start              Install host dependencies (if needed), download/install
                     DDX Fitness, and start Android + mitmproxy containers.
  connect            Check/install adb and scrcpy, connect to Android, launch
                     DDX Fitness, and open its screen in a desktop window.
  view               Alias for connect.
  launch             Launch DDX Fitness inside the running Android container.
  status             Show container and ADB status, plus the mitmweb address.
  shell              Open an interactive ADB shell in Android.
  logs               Follow Android container logs.
  export [FILE]      Export a mitmproxy capture to HAR. If FILE is omitted,
                     use the current session capture.
  stop               Stop the Android and proxy containers.
  reset              Stop the lab and remove its containers/networks/data.

Examples:
  sudo $0 start
  sudo $0 connect
  sudo $0 status
  sudo $0 export
  sudo $0 stop

Configuration environment variables:
  NETLAB_DIR         Lab data directory (default: <repo>/ddx-netlab)
  SESSION            Capture session name (default: generated timestamp)
  APK_URL            APK/XAPK download URL (default: APKPure latest endpoint)
  APK_VERSION        APKPure version selector (default: latest)
  REDROID_IMAGE      Redroid image (default: redroid/redroid:11.0.0-latest; needs arm64/native bridge for DDX)
  MITM_IMAGE         mitmproxy image (default: mitmproxy/mitmproxy:latest)

Notes:
  - Run start/connect from an Ubuntu/Debian host. connect needs a graphical
    desktop session; it will not open a window in a headless SSH session.
  - Redroid requires a compatible Linux kernel with Binder support and Docker
    privileged-container access. A dedicated Linux VM is recommended.
  - Android sits on an internal Docker network, so ADB is the container IP
    (shown by status/start), not 127.0.0.1:5555.
  - The raw mitmproxy capture may contain credentials and personal data.
    Treat captures as sensitive and share them only after review.
  - Use only on apps/accounts and traffic you are authorized to inspect.
EOF
}

case "${1:-start}" in
  help|-h|--help) show_help ;;
  start) start_all ;;
  stop) need_root; stop_all ;;
  reset) need_root; reset_all ;;
  status) status ;;
  export) shift; export_har "${1:-}" ;;
  shell)
    resolve_adb_serial
    adb connect "$ADB_SERIAL" >/dev/null 2>&1 || true
    adb -s "$ADB_SERIAL" shell
    ;;
  launch)
    resolve_adb_serial
    adb connect "$ADB_SERIAL" >/dev/null 2>&1 || true
    adb -s "$ADB_SERIAL" shell monkey -p "$APP_ID" 1
    ;;
  connect|view) connect_app ;;
  logs) docker logs -f "$ANDROID_NAME" ;;
  *) echo "Unknown command: $1" >&2; echo "Run 'sudo $0 help' for usage." >&2; exit 2 ;;
esac
