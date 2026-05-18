#!/usr/bin/env bash
# k_tile_builder 헬스체크 스크립트
#
# - DB ping (pg_isready)
# - conda env 'k_tile_builder' 존재 여부
# - Docker daemon (실패해도 fatal 아님 — Phase 2부터 필요)
# - API 헬스 (선택, FastAPI가 떠있을 때만)
#
# 사용법:
#   ./scripts/health.sh
#
# Exit code:
#   0 — DB와 conda env가 정상 (Docker/API는 warning만)
#   1 — DB 또는 conda env 실패 (Phase 1 필수 조건 미충족)

set -u

DB_HOST="${DB_HOST:-localhost}"
DB_PORT="${DB_PORT:-5432}"
DB_USER="${DB_USER:-k_tile_user}"
DB_NAME="${DB_NAME:-k_tile}"
API_URL="${API_URL:-http://localhost:8000/health}"
ENV_NAME="${ENV_NAME:-k_tile_builder}"

PASS="[ OK ]"
WARN="[WARN]"
FAIL="[FAIL]"

exit_code=0

echo "=== k_tile_builder health check ==="
echo

# 1) DB ping
echo "-- 1. PostgreSQL --"
if command -v pg_isready >/dev/null 2>&1; then
  if pg_isready -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" >/dev/null 2>&1; then
    echo "$PASS pg_isready: $DB_HOST:$DB_PORT user=$DB_USER"
  else
    echo "$FAIL pg_isready: $DB_HOST:$DB_PORT 응답 없음. PostgreSQL이 실행 중인지 확인하세요."
    echo "       macOS:  brew services start postgresql@16  (또는 Postgres.app 실행)"
    echo "       Linux:  sudo systemctl start postgresql"
    exit_code=1
  fi
else
  echo "$WARN pg_isready 명령을 찾을 수 없습니다. PostgreSQL client tools 설치 필요."
  echo "       macOS: brew install libpq && brew link --force libpq"
fi
echo

# 2) conda env 존재 확인
echo "-- 2. conda env ($ENV_NAME) --"
if command -v conda >/dev/null 2>&1; then
  if conda env list 2>/dev/null | awk '{print $1}' | grep -Fxq "$ENV_NAME"; then
    echo "$PASS conda env '$ENV_NAME' 존재"
  else
    echo "$FAIL conda env '$ENV_NAME' 없음. 'conda env create -f environment.yml' 실행 필요."
    exit_code=1
  fi
else
  echo "$FAIL conda 명령을 찾을 수 없습니다. miniconda/anaconda 설치 필요."
  exit_code=1
fi
echo

# 3) Docker daemon (Phase 2부터 필수, Phase 1엔 warning)
echo "-- 3. Docker daemon --"
if command -v docker >/dev/null 2>&1; then
  if docker info >/dev/null 2>&1; then
    server_version=$(docker version --format '{{.Server.Version}}' 2>/dev/null || echo "unknown")
    echo "$PASS docker daemon 동작 중 (server $server_version)"
  else
    echo "$WARN docker daemon 미실행. Phase 2(타일 빌드) 시작 전에 Docker Desktop을 켜야 합니다."
  fi
else
  echo "$WARN docker CLI 없음. Phase 2부터 필요."
fi
echo

# 4) API 헬스체크 (선택)
echo "-- 4. FastAPI /health (선택) --"
if command -v curl >/dev/null 2>&1; then
  http_code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 2 "$API_URL" 2>/dev/null || echo "000")
  if [ "$http_code" = "200" ]; then
    echo "$PASS $API_URL -> 200"
  elif [ "$http_code" = "000" ]; then
    echo "$WARN API 미동작 (uvicorn이 아직 안 떴거나 /health 엔드포인트 미구현). skip."
  else
    echo "$WARN $API_URL -> HTTP $http_code"
  fi
else
  echo "$WARN curl 없음. API 헬스체크 건너뜀."
fi
echo

echo "=== 완료 (exit $exit_code) ==="
exit $exit_code
