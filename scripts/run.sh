#!/usr/bin/env bash
# k_tile_builder 통합 실행 스크립트 (개발용)
#
# 1) 사전 점검: health.sh 호출 (DB + conda env 필수, Docker는 warning)
# 2) FastAPI(uvicorn)를 백그라운드로 시동 → logs/api.log
# 3) Frontend(vite)를 백그라운드로 시동 → logs/frontend.log
# 4) 양쪽 로그를 tail -F 로 한 화면에 흘려준다
# 5) Ctrl-C 한 번으로 둘 다 정리
#
# 사용법:
#   ./scripts/run.sh                # 전체 시동
#   ./scripts/run.sh --no-frontend  # 백엔드만 (API 디버깅용)
#   ./scripts/run.sh --no-backend   # 프론트만 (UI 작업용)
#
# 환경변수 오버라이드:
#   API_HOST=0.0.0.0 API_PORT=8000 ./scripts/run.sh
#   ENV_NAME=other_env ./scripts/run.sh
#
# Exit code:
#   0  — 정상 종료 (Ctrl-C로 cleanup 완료)
#   1  — 사전 점검 실패 (DB/conda env)
#   2  — 사용자 인자 오류

set -u

# --- 설정 -----------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="$PROJECT_ROOT/logs"

# 루트 .env 를 단일 환경변수 소스로 사용 (backend / frontend / 본 스크립트 공통).
# 파일이 없으면 조용히 통과. 셸에 이미 export 된 변수는 .env 로 덮어쓰지 않는다.
if [ -f "$PROJECT_ROOT/.env" ]; then
  set -a
  # shellcheck source=/dev/null
  . "$PROJECT_ROOT/.env"
  set +a
fi

ENV_NAME="${ENV_NAME:-k_tile_builder}"
API_HOST="${API_HOST:-127.0.0.1}"
API_PORT="${API_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"

start_backend=1
start_frontend=1

for arg in "$@"; do
  case "$arg" in
    --no-frontend) start_frontend=0 ;;
    --no-backend)  start_backend=0 ;;
    -h|--help)
      sed -n '2,18p' "$0"
      exit 0
      ;;
    *)
      echo "[run.sh] 알 수 없는 옵션: $arg" >&2
      exit 2
      ;;
  esac
done

if [ "$start_backend" -eq 0 ] && [ "$start_frontend" -eq 0 ]; then
  echo "[run.sh] --no-frontend 와 --no-backend 를 동시에 줄 수 없습니다." >&2
  exit 2
fi

mkdir -p "$LOG_DIR"

# --- 1) 사전 점검 ----------------------------------------------------------
echo "=== 사전 점검 (scripts/health.sh) ==="
if ! "$SCRIPT_DIR/health.sh"; then
  echo "[run.sh] 사전 점검 실패. DB 또는 conda env를 먼저 준비하세요." >&2
  exit 1
fi
echo

# --- 2) 자원 충돌 점검 -----------------------------------------------------
port_in_use() {
  # lsof가 macOS/Linux 모두 있음. -t로 PID만, 결과 있으면 true.
  [ -n "$(lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null || true)" ]
}

if [ "$start_backend" -eq 1 ] && port_in_use "$API_PORT"; then
  echo "[run.sh] 포트 $API_PORT 이미 사용 중. 다른 uvicorn 인스턴스를 끄거나 API_PORT=... 로 바꿔주세요." >&2
  exit 1
fi
if [ "$start_frontend" -eq 1 ] && port_in_use "$FRONTEND_PORT"; then
  echo "[run.sh] 포트 $FRONTEND_PORT 이미 사용 중. 다른 vite를 끄거나 FRONTEND_PORT=... 로 바꿔주세요." >&2
  exit 1
fi

# --- 3) conda env 경로 확인 (backend용) -----------------------------------
ENV_PREFIX=""
if [ "$start_backend" -eq 1 ]; then
  ENV_PREFIX=$(conda env list 2>/dev/null \
    | awk -v n="$ENV_NAME" '$1==n {print $NF; exit}')
  if [ -z "$ENV_PREFIX" ] || [ ! -x "$ENV_PREFIX/bin/uvicorn" ]; then
    echo "[run.sh] conda env '$ENV_NAME' 의 uvicorn 을 찾지 못했습니다. ($ENV_PREFIX)" >&2
    echo "         'conda env create -f environment.yml' 또는 'conda env update -f environment.yml' 실행 필요." >&2
    exit 1
  fi
fi

# --- 4) PID/cleanup --------------------------------------------------------
API_PID=""
FE_PID=""
TAIL_PID=""

cleanup() {
  echo
  echo "=== 종료 신호 수신, 정리 중... ==="
  if [ -n "$TAIL_PID" ]; then
    kill "$TAIL_PID" 2>/dev/null || true
  fi
  if [ -n "$API_PID" ]; then
    echo "  - uvicorn(pid $API_PID) 종료"
    kill "$API_PID" 2>/dev/null || true
  fi
  if [ -n "$FE_PID" ]; then
    echo "  - vite(pid $FE_PID) 종료"
    kill "$FE_PID" 2>/dev/null || true
  fi
  # 자식이 깔끔하게 닫히도록 잠깐 대기
  wait 2>/dev/null || true
  echo "=== 종료 완료 ==="
  exit 0
}
trap cleanup INT TERM

# --- 5) backend (uvicorn) -------------------------------------------------
if [ "$start_backend" -eq 1 ]; then
  : > "$LOG_DIR/api.log"
  echo "[run.sh] uvicorn 시동: $ENV_PREFIX/bin/uvicorn backend.main:app --reload --host $API_HOST --port $API_PORT"
  (
    cd "$PROJECT_ROOT"
    exec "$ENV_PREFIX/bin/uvicorn" backend.main:app \
      --reload \
      --host "$API_HOST" \
      --port "$API_PORT" \
      >>"$LOG_DIR/api.log" 2>&1
  ) &
  API_PID=$!
  echo "  → pid $API_PID, log: $LOG_DIR/api.log"
fi

# --- 6) frontend (vite) ----------------------------------------------------
if [ "$start_frontend" -eq 1 ]; then
  if [ ! -d "$PROJECT_ROOT/frontend/node_modules" ]; then
    echo "[run.sh] frontend/node_modules 없음 → 'npm install' 먼저 실행하세요." >&2
    cleanup
    exit 1
  fi
  : > "$LOG_DIR/frontend.log"
  echo "[run.sh] vite 시동: (frontend/) npm run dev -- --port $FRONTEND_PORT"
  (
    cd "$PROJECT_ROOT/frontend"
    exec npm run dev -- --port "$FRONTEND_PORT" \
      >>"$LOG_DIR/frontend.log" 2>&1
  ) &
  FE_PID=$!
  echo "  → pid $FE_PID, log: $LOG_DIR/frontend.log"
fi

echo
echo "=================================================================="
[ "$start_backend"  -eq 1 ] && echo "  API     : http://$API_HOST:$API_PORT/docs   (health: /health)"
[ "$start_frontend" -eq 1 ] && echo "  Frontend: http://localhost:$FRONTEND_PORT"
echo "  로그    : tail -F $LOG_DIR/{api,frontend}.log"
echo "  종료    : Ctrl-C (한 번)"
echo "=================================================================="
echo

# --- 7) 로그 스트리밍 (포어그라운드 점유) ----------------------------------
LOG_FILES=()
[ "$start_backend"  -eq 1 ] && LOG_FILES+=("$LOG_DIR/api.log")
[ "$start_frontend" -eq 1 ] && LOG_FILES+=("$LOG_DIR/frontend.log")

# tail -F 로 양쪽 로그를 모두 흘려보낸다. tail의 헤더(==> file <==)가 출처를 알려줌.
tail -n 0 -F "${LOG_FILES[@]}" &
TAIL_PID=$!

# 자식 중 하나가 죽으면 알람 후 정리
while :; do
  if [ -n "$API_PID" ] && ! kill -0 "$API_PID" 2>/dev/null; then
    echo "[run.sh] uvicorn(pid $API_PID) 가 종료됨. 다른 자식도 정리합니다." >&2
    API_PID=""
    cleanup
  fi
  if [ -n "$FE_PID" ] && ! kill -0 "$FE_PID" 2>/dev/null; then
    echo "[run.sh] vite(pid $FE_PID) 가 종료됨. 다른 자식도 정리합니다." >&2
    FE_PID=""
    cleanup
  fi
  sleep 2
done
