#!/usr/bin/env bash
# backend 컨테이너 진입점.
# storage/logs 디렉토리 보장 → uvicorn 시동.
# 메타데이터 DB 는 기본 SQLite(storage/k_tile.db) — 없으면 앱이 스키마까지 생성.

set -euo pipefail

cd /app

: "${API_HOST:=0.0.0.0}"
: "${API_PORT:=8000}"

# storage / log 디렉토리 보장 (compose 가 bind mount 만 해주고 디렉토리는 만들 책임 없음).
mkdir -p "${STORAGE_ROOT:-/app/storage}/tiles" \
         "${STORAGE_ROOT:-/app/storage}/sources" \
         "${STORAGE_ROOT:-/app/storage}/inspect_tmp" \
         "${LOG_ROOT:-/app/logs}"

# --- STORAGE_HOST_ROOT 자동 발견 ---------------------------------------------
# sibling docker run 의 bind mount source 는 호스트 절대경로여야 한다 (worker
# 의 docker_env.to_host_path 가 prefix 치환에 사용). 사용자가 명시하지 않았으면
# /proc/self/mountinfo 에서 STORAGE_ROOT 의 호스트 source 를 읽어 자동 설정한다.
# mountinfo 는 공백을 \040 으로 escape 해두므로 python 으로 안전 파싱.
if [ -z "${STORAGE_HOST_ROOT:-}" ]; then
  DETECTED="$(python - <<'PY'
import os
target = os.environ.get("STORAGE_ROOT", "/app/storage").rstrip("/")
try:
    with open("/proc/self/mountinfo") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 6:
                continue
            root, mountpoint = parts[3], parts[4]
            # \040 (octal space) 등 escape 복원
            mountpoint = mountpoint.encode().decode("unicode_escape")
            if mountpoint.rstrip("/") == target:
                print(root.encode().decode("unicode_escape"))
                break
except FileNotFoundError:
    pass
PY
)"
  if [ -n "$DETECTED" ]; then
    export STORAGE_HOST_ROOT="$DETECTED"
    echo "[entrypoint] auto-detected STORAGE_HOST_ROOT=$STORAGE_HOST_ROOT"
  else
    echo "[entrypoint] warning: STORAGE_HOST_ROOT not set and mountinfo lookup failed — sibling docker bind mounts will fall back to in-container paths (likely empty on host)." >&2
  fi
fi

# --- uvicorn 시동 (메타데이터 DB 스키마는 앱 기동 시 자동 생성) ---
echo "[entrypoint] starting uvicorn on ${API_HOST}:${API_PORT}"
exec uvicorn backend.main:app \
    --host "${API_HOST}" \
    --port "${API_PORT}" \
    --proxy-headers \
    --forwarded-allow-ips "*"
