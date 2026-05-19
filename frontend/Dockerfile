# syntax=docker/dockerfile:1.6
#
# frontend 컨테이너 (multi-stage).
# 1) node:20-alpine 에서 vite 빌드 → /app/frontend/dist
# 2) nginx:alpine 으로 정적 호스팅 + /api/, /tiles/, /health 를 backend 로 프록시.
#
# 외부에서 접근 가능한 단일 진입점. 80 포트 listen — compose 가 ${WEB_PORT}:80
# 으로 매핑한다.

# --- Builder ------------------------------------------------------------------
FROM node:20-alpine AS builder

WORKDIR /app/frontend

# 의존성 캐시 layer
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend ./

# Vite 는 frontend/vite.config.js 의 envDir 로 부모 디렉토리(/app)를 본다.
# 컨테이너 안에서는 빈 .env 만 깔아둔 뒤 VITE_* 를 build-arg / env 로 주입.
ARG VITE_API_BASE_URL=
ARG VITE_CESIUM_ION_TOKEN=
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_CESIUM_ION_TOKEN=${VITE_CESIUM_ION_TOKEN}

RUN mkdir -p /app && : > /app/.env \
    && npm run build

# --- Runtime ------------------------------------------------------------------
FROM nginx:1.27-alpine

# 정적 산출물 + Nginx 설정.
COPY --from=builder /app/frontend/dist /usr/share/nginx/html
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

# Nginx 기본 entrypoint/CMD 사용. 헬스체크는 compose 에서 정의.
