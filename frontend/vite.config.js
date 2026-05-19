import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import cesium from 'vite-plugin-cesium';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// 프로젝트 루트(frontend/ 의 부모) — backend/scripts 와 공유하는 .env 위치.
const ROOT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

export default defineConfig(({ mode }) => {
  // VITE_* 는 클라이언트로 노출되고, 비-VITE 변수(FRONTEND_PORT 등)는
  // dev server 설정용으로만 사용한다. 4번째 인자 '' → 접두사 필터 해제.
  const env = loadEnv(mode, ROOT_DIR, '');
  return {
    envDir: ROOT_DIR,
    plugins: [react(), cesium()],
    server: {
      port: Number(env.FRONTEND_PORT) || 5173,
    },
  };
});
