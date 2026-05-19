import axios from 'axios';

// Docker 배포 시 frontend Nginx 가 /api/, /tiles/, /health 를 backend 로 프록시.
// 그래서 base URL 은 빈 문자열(같은 origin) 이 기본값. 로컬 개발에서
// vite proxy 를 안 쓰는 경우에만 VITE_API_BASE_URL 로 절대 URL 을 지정.
export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? '',
  timeout: 30000,
});
