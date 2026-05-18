---
name: cesium-viewer-development
description: Cesium 타일 빌드 서비스의 React+Cesium 프론트엔드 개발. 타일셋 목록(/), 업로드 폼(/upload, 드래그앤드롭+진행률), Cesium 뷰어(/viewer/{id}, tile_type별 분기 로드), API 클라이언트, 상태 폴링, bbox zoom-to를 만들거나 수정할 때 반드시 사용. frontend/ 디렉토리, UrlTemplateImageryProvider/CesiumTerrainProvider/Cesium3DTileset 코드를 다룰 때 트리거된다. **언어는 JavaScript 전용 — `.jsx`/`.js`만, `.tsx`/`.ts` 금지**.
---

# Cesium Viewer Development

React + Vite + vanilla Cesium 프론트엔드 표준. **JavaScript 전용** (TypeScript 사용 금지).

## 0. 언어 정책

- `.tsx`/`.ts`/`tsconfig.json` 사용 금지. `typescript`, `@types/*` 의존성 추가 금지.
- 타입이 필요한 경계(API 응답 shape, 함수 인자/반환)는 **JSDoc 주석**으로 표기하고, 원본 스키마는 `_workspace/backend_api_contract.md`(Pydantic 스키마 미러)를 단일 진실로 한다.
- tile_type / status 등 enum류 상수는 `src/constants/`에서 한 곳에서 관리하고, 컴포넌트는 이를 import해서 사용한다.

## 1. 디렉토리 구조

```
frontend/
├── index.html
├── vite.config.js
├── package.json          # typescript / @types/* 없음
├── src/
│   ├── main.jsx
│   ├── App.jsx
│   ├── api/
│   │   ├── client.js              # axios 인스턴스, 베이스 URL
│   │   └── tilesets.js            # API 호출 함수 (JSDoc 주석)
│   ├── constants/
│   │   └── tileTypes.js           # TILE_TYPES / TILESET_STATUSES / TILE_TYPE_LABELS
│   ├── pages/
│   │   ├── TilesetList.jsx        # /
│   │   ├── Upload.jsx             # /upload
│   │   └── Viewer.jsx             # /viewer/:id
│   ├── components/
│   │   ├── TilesetCard.jsx
│   │   ├── BuildStatusBadge.jsx
│   │   ├── UploadDropzone.jsx
│   │   └── CesiumViewer.jsx       # tile_type별 분기 로드의 핵심
│   └── hooks/
│       ├── useTileset.js
│       └── useBuildStatusPolling.js
└── public/
    └── cesium/                    # Cesium 정적 asset (vite-plugin-cesium 권장)
```

## 2. API 응답 shape (snake_case 유지)

`tileset-schema` 스킬 §3 / Pydantic 스키마와 정확히 일치해야 한다. JavaScript에는 컴파일타임 타입이 없으므로, 코드 어시스트와 회귀 방지를 위해 **JSDoc `@typedef`**를 사용한다. 원본은 backend의 Pydantic 정의가 단일 진실이다.

```js
// src/api/tilesets.js 상단

/**
 * @typedef {'wmts' | 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm'} TileType
 * @typedef {'pending' | 'building' | 'done' | 'failed'} TilesetStatus
 *
 * @typedef {{ type: 'Polygon', coordinates: number[][][] }} BBox
 *
 * @typedef {Object} Tileset
 * @property {string} id
 * @property {string} name
 * @property {string | null} description
 * @property {TileType} tile_type
 * @property {TilesetStatus} status
 * @property {string | null} source_crs
 * @property {string} output_crs
 * @property {BBox | null} bbox
 * @property {number | null} zoom_min
 * @property {number | null} zoom_max
 * @property {string} created_at
 * @property {string} updated_at
 * @property {string | null} error_message
 * @property {string | null} viewer_url_template
 */
```

camelCase 변환은 하지 않는다 — API와 동일하게 유지하여 mismatch 위험 제거.

상수는 `src/constants/tileTypes.js`에서 단일 관리:
```js
export const TILE_TYPES = ['wmts', 'terrain', '3dtiles_mago', '3dtiles_pg2b3dm'];
export const TILESET_STATUSES = ['pending', 'building', 'done', 'failed'];
export const TILE_TYPE_LABELS = {
  wmts: 'WMTS (래스터 2D)',
  terrain: 'Terrain (지형 3D)',
  '3dtiles_mago': '3D Tiles (mago)',
  '3dtiles_pg2b3dm': '3D Tiles (pg2b3dm)',
};
```

## 3. API 클라이언트

```js
// src/api/client.js
import axios from 'axios';
export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000',
});

// src/api/tilesets.js
import { api } from './client';

/** @returns {Promise<Tileset[]>} */
export async function listTilesets() {
  const { data } = await api.get('/api/tilesets');
  return data;
}

/** @param {string} id @returns {Promise<Tileset>} */
export async function getTileset(id) {
  const { data } = await api.get(`/api/tilesets/${id}`);
  return data;
}

/** @param {string} id @returns {Promise<{ status: TilesetStatus, updated_at: string }>} */
export async function getTilesetStatus(id) {
  const { data } = await api.get(`/api/tilesets/${id}/status`);
  return data;
}

/**
 * @param {{ name: string, description?: string, tile_type: TileType,
 *           source_crs: string, output_crs?: string, file: File }} args
 * @returns {Promise<Tileset>}
 */
export async function uploadTileset(args) {
  const form = new FormData();
  form.append('name', args.name);
  if (args.description) form.append('description', args.description);
  form.append('tile_type', args.tile_type);
  form.append('source_crs', args.source_crs);
  if (args.output_crs) form.append('output_crs', args.output_crs);
  form.append('file', args.file);
  const { data } = await api.post('/api/tilesets/upload', form);
  return data;
}
```

## 4. 폴링 훅

```js
// src/hooks/useBuildStatusPolling.js
import { useEffect, useState } from 'react';
import { getTilesetStatus } from '../api/tilesets';

/**
 * 지수 백오프 폴링. done/failed에서 종료.
 * @param {string | undefined} id
 * @param {boolean} [enabled=true]
 * @returns {TilesetStatus | null}
 */
export function useBuildStatusPolling(id, enabled = true) {
  const [status, setStatus] = useState(null);
  useEffect(() => {
    if (!id || !enabled) return;
    let cancelled = false;
    let delay = 2000;
    let timer;
    const tick = async () => {
      try {
        const s = await getTilesetStatus(id);
        if (cancelled) return;
        setStatus(s.status);
        if (s.status === 'done' || s.status === 'failed') return;
      } catch {/* retry */}
      delay = Math.min(delay * 1.5, 10000);
      timer = setTimeout(tick, delay);
    };
    tick();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [id, enabled]);
  return status;
}
```

지수 백오프로 2s → 3s → 4.5s → ... → 10s 상한.

## 5. Cesium 뷰어 — 핵심 분기 로직

```jsx
// src/components/CesiumViewer.jsx
import { useEffect, useRef } from 'react';
import * as Cesium from 'cesium';

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000';

/** @param {{ tileset: Tileset }} props */
export function CesiumViewer({ tileset }) {
  const containerRef = useRef(null);
  useEffect(() => {
    if (!containerRef.current) return;
    const viewer = new Cesium.Viewer(containerRef.current, {
      timeline: false, animation: false,
    });

    (async () => {
      switch (tileset.tile_type) {
        case 'wmts': {
          const provider = new Cesium.UrlTemplateImageryProvider({
            url: `${API_BASE}/tiles/${tileset.id}/{z}/{x}/{y}.png`,
            minimumLevel: tileset.zoom_min ?? 0,
            maximumLevel: tileset.zoom_max ?? 18,
          });
          viewer.imageryLayers.addImageryProvider(provider);
          zoomToBBox(viewer, tileset.bbox);
          break;
        }
        case 'terrain': {
          const provider = await Cesium.CesiumTerrainProvider.fromUrl(
            `${API_BASE}/tiles/${tileset.id}`,
            { requestVertexNormals: true }
          );
          viewer.terrainProvider = provider;
          zoomToBBox(viewer, tileset.bbox);
          break;
        }
        case '3dtiles_mago':
        case '3dtiles_pg2b3dm': {
          const ts = await Cesium.Cesium3DTileset.fromUrl(
            `${API_BASE}/tiles/${tileset.id}/tileset.json`
          );
          viewer.scene.primitives.add(ts);
          await viewer.zoomTo(ts);
          break;
        }
      }
    })();

    return () => viewer.destroy();
  }, [tileset]);

  return <div ref={containerRef} style={{ width: '100%', height: '100%' }} />;
}

function zoomToBBox(viewer, bbox) {
  if (!bbox) return;
  const [west, south] = bbox.coordinates[0][0];
  const [east, north] = bbox.coordinates[0][2];
  viewer.camera.flyTo({
    destination: Cesium.Rectangle.fromDegrees(west, south, east, north),
  });
}
```

**중요:** Cesium 4.5+ API는 `fromUrl` 정적 메서드 사용. 구버전 `new CesiumTerrainProvider({...})` 패턴은 deprecated.

## 6. 업로드 페이지

```jsx
// src/pages/Upload.jsx (요약)
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { uploadTileset } from '../api/tilesets';
import { TILE_TYPES, TILE_TYPE_LABELS } from '../constants/tileTypes';

export function Upload() {
  const navigate = useNavigate();
  const [tileType, setTileType] = useState('wmts');
  const [name, setName] = useState('');
  const [sourceCrs, setSourceCrs] = useState('');
  const [file, setFile] = useState(null);

  const onSubmit = async (e) => {
    e.preventDefault();
    const tileset = await uploadTileset({ name, tile_type: tileType, source_crs: sourceCrs, file });
    navigate(`/viewer/${tileset.id}`);  // 뷰어로 즉시 이동, 빌드 진행은 뷰어에서 폴링
  };

  return (
    <form onSubmit={onSubmit}>
      <RadioGroup
        options={TILE_TYPES}
        labels={TILE_TYPE_LABELS}
        value={tileType}
        onChange={setTileType}
      />
      <input type="text" placeholder="타일셋 이름" value={name} onChange={(e) => setName(e.target.value)} required />
      <input type="text" placeholder="원천 좌표계 (예: EPSG:5186)" value={sourceCrs} onChange={(e) => setSourceCrs(e.target.value)} required />
      <UploadDropzone onDrop={setFile} />
      <button type="submit" disabled={!file || !name}>빌드 시작</button>
    </form>
  );
}
```

## 7. 뷰어 페이지 (폴링 통합)

```jsx
// src/pages/Viewer.jsx
import { useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getTileset } from '../api/tilesets';
import { useBuildStatusPolling } from '../hooks/useBuildStatusPolling';
import { CesiumViewer } from '../components/CesiumViewer';

export function Viewer() {
  const { id } = useParams();
  const status = useBuildStatusPolling(id, true);
  const { data: tileset } = useQuery({
    queryKey: ['tileset', id, status],
    queryFn: () => getTileset(id),
    enabled: !!id && (status === 'done' || status === 'failed'),
  });

  if (!status) return <div>로딩...</div>;
  if (status === 'pending' || status === 'building') return <div>빌드 중... ({status})</div>;
  if (status === 'failed') return <ErrorPanel tileset={tileset} />;
  if (status === 'done' && tileset) {
    return (
      <div style={{ display: 'flex', height: '100vh' }}>
        <aside style={{ width: 300 }}><MetadataPanel tileset={tileset} /></aside>
        <main style={{ flex: 1 }}><CesiumViewer tileset={tileset} /></main>
      </div>
    );
  }
  return null;
}
```

## 8. Vite + Cesium 설정

`vite.config.js`:
```js
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import cesium from 'vite-plugin-cesium';

export default defineConfig({
  plugins: [react(), cesium()],
  server: { port: 5173 },
});
```

Cesium의 정적 assets는 vite-plugin-cesium이 자동 복사. Cesium Ion 토큰 필요 시:
```js
// src/main.jsx
import * as Cesium from 'cesium';
Cesium.Ion.defaultAccessToken = import.meta.env.VITE_CESIUM_ION_TOKEN;
```

토큰 없어도 기본 imagery는 사용 가능 (Bing 등 일부만 제한).

## 9. 변경 통지

- API contract 변경 요청 → `_workspace/frontend_api_requests.md` 작성 → backend-engineer에게 SendMessage
- 페이지 라우트 추가/변경 → `_workspace/frontend_pages.md` 업데이트
- 뷰어에서 타일 로드 실패 발견 → worker-engineer에게 회귀 보고
