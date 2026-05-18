import { useEffect, useRef, useState } from 'react';
import * as Cesium from 'cesium';
import 'cesium/Build/Cesium/Widgets/widgets.css';

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000';
const ION_TOKEN = import.meta.env.VITE_CESIUM_ION_TOKEN;

// Ion 토큰은 마운트 시 1회만 설정.
let ionTokenApplied = false;
function ensureIonToken() {
  if (ionTokenApplied) return;
  if (ION_TOKEN) {
    Cesium.Ion.defaultAccessToken = ION_TOKEN;
  }
  ionTokenApplied = true;
}

/**
 * tile_type별 분기 로드를 수행하는 Cesium 뷰어.
 * Phase 4 기준으로 'wmts' / 'terrain' / '3dtiles_mago' / '3dtiles_pg2b3dm' 모두 실제 로드.
 *
 * @param {{ tileset: import('../api/tilesets').TilesetRead }} props
 */
export function CesiumViewer({ tileset }) {
  const containerRef = useRef(null);
  const viewerRef = useRef(null);
  const [unsupportedMessage, setUnsupportedMessage] = useState(null);

  useEffect(() => {
    if (!containerRef.current || !tileset) return;
    ensureIonToken();

    const viewer = new Cesium.Viewer(containerRef.current, {
      timeline: false,
      animation: false,
      // InfoBox 는 피처 description 용 sandbox iframe(allow-scripts 없음)을 만드는데
      // Cesium 이 내부 스타일 주입을 시도하다가 "Blocked script execution in
      // 'about:blank' ..." 콘솔 경고를 일관되게 띄운다. WMTS/Terrain 뷰어는 피처
      // 선택 동작이 필요 없으므로 InfoBox + SelectionIndicator 위젯 자체를 비활성화.
      // (Phase 4 에서 3D Tiles 피처 클릭 기능을 추가할 때 다시 켤지 결정한다.)
      infoBox: false,
      selectionIndicator: false,
    });
    viewerRef.current = viewer;

    setUnsupportedMessage(null);

    try {
      if (tileset.tile_type === 'wmts') {
        const provider = new Cesium.UrlTemplateImageryProvider({
          url: `${API_BASE}/tiles/${tileset.id}/{z}/{x}/{y}.png`,
          minimumLevel: tileset.zoom_min ?? 0,
          maximumLevel: tileset.zoom_max ?? 18,
        });
        viewer.imageryLayers.addImageryProvider(provider);
        flyToBBox(viewer, tileset.bbox);
      } else if (tileset.tile_type === 'terrain') {
        // Cesium 1.140.0 — async factory `CesiumTerrainProvider.fromUrl` (1.104+에서 ctor deprecated).
        // 디렉토리 URL을 넘기면 Cesium이 `layer.json` → `{z}/{x}/{y}.terrain` 순으로 fetch한다.
        const terrainUrl = `${API_BASE}/tiles/${tileset.id}`;
        Cesium.CesiumTerrainProvider.fromUrl(terrainUrl, { requestVertexNormals: true })
          .then((provider) => {
            if (!viewerRef.current || viewerRef.current.isDestroyed()) return;
            viewerRef.current.terrainProvider = provider;
            flyToBBox(viewerRef.current, tileset.bbox);
          })
          .catch((err) => {
            if (!viewerRef.current || viewerRef.current.isDestroyed()) return;
            console.error('[CesiumViewer] terrain provider load failed', err);
            setUnsupportedMessage('Terrain provider 로드 실패 — 빌드된 layer.json 확인 필요');
          });
      } else if (
        tileset.tile_type === '3dtiles_mago' ||
        tileset.tile_type === '3dtiles_pg2b3dm'
      ) {
        // Cesium 1.140.0 — async factory `Cesium3DTileset.fromUrl`.
        // 3D Tiles는 ECEF 절대좌표라 bounding volume 기반 zoomTo가 bbox flyTo보다 정확.
        // terrain 분기와 동일한 StrictMode 안전 패턴(viewerRef + isDestroyed 가드) 사용.
        const tilesetUrl = `${API_BASE}/tiles/${tileset.id}/tileset.json`;
        Cesium.Cesium3DTileset.fromUrl(tilesetUrl)
          .then((tileset3d) => {
            if (!viewerRef.current || viewerRef.current.isDestroyed()) return;
            viewerRef.current.scene.primitives.add(tileset3d);
            // zoomTo는 bounding volume 기반 — bbox 4326 polygon보다 정확하므로 fallback 없이 사용.
            return viewerRef.current.zoomTo(tileset3d);
          })
          .catch((err) => {
            if (!viewerRef.current || viewerRef.current.isDestroyed()) return;
            console.error('[CesiumViewer] 3dtiles load failed', err);
            setUnsupportedMessage(
              '3D Tiles 로드 실패 — tileset.json 또는 b3dm 경로 확인 필요',
            );
          });
      } else {
        // 미래 tile_type 방어용 — 현재 4종 외 예상치 못한 타입 대비.
        setUnsupportedMessage(
          `${tileset.tile_type} 타일 로드는 지원되지 않습니다.`,
        );
      }
    } catch (err) {
      // 안전망: 뷰어 초기화 자체는 살려둔다.
      console.error('[CesiumViewer] tile load failed', err);
    }

    return () => {
      if (viewerRef.current && !viewerRef.current.isDestroyed()) {
        viewerRef.current.destroy();
      }
      viewerRef.current = null;
    };
  }, [tileset]);

  return (
    <div style={{ position: 'relative', width: '100%', height: 'calc(100vh - 100px)' }}>
      <div ref={containerRef} style={{ width: '100%', height: '100%' }} />
      {unsupportedMessage && (
        <div style={overlayStyle}>{unsupportedMessage}</div>
      )}
    </div>
  );
}

function flyToBBox(viewer, bbox) {
  if (!bbox || !bbox.coordinates || !bbox.coordinates[0]) return;
  const ring = bbox.coordinates[0];
  if (ring.length < 3) return;

  let west = Infinity;
  let south = Infinity;
  let east = -Infinity;
  let north = -Infinity;
  for (const [lon, lat] of ring) {
    if (lon < west) west = lon;
    if (lon > east) east = lon;
    if (lat < south) south = lat;
    if (lat > north) north = lat;
  }
  if (!Number.isFinite(west) || !Number.isFinite(east)) return;

  viewer.camera.flyTo({
    destination: Cesium.Rectangle.fromDegrees(west, south, east, north),
    duration: 1.5,
  });
}

const overlayStyle = {
  position: 'absolute',
  top: 16,
  left: 16,
  padding: '8px 12px',
  background: 'rgba(0, 0, 0, 0.7)',
  color: '#fff',
  borderRadius: 4,
  fontSize: 13,
};
