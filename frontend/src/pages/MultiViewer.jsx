import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import * as Cesium from 'cesium';
import 'cesium/Build/Cesium/Widgets/widgets.css';
import { listTilesets } from '../api/tilesets';
import { NavBar } from '../components/ui/NavBar';
import { Card } from '../components/ui/Card';
import { Button } from '../components/ui/Button';
import { Select } from '../components/ui/Select';
import { Field } from '../components/ui/Field';
import './MultiViewer.css';

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000';
const ION_TOKEN = import.meta.env.VITE_CESIUM_ION_TOKEN;

let ionTokenApplied = false;
function ensureIonToken() {
  if (ionTokenApplied) return;
  if (ION_TOKEN) Cesium.Ion.defaultAccessToken = ION_TOKEN;
  ionTokenApplied = true;
}

/**
 * bbox GeoJSON Polygon → viewer.camera.flyTo 호출.
 * @param {Cesium.Viewer} viewer
 * @param {{ type: 'Polygon', coordinates: number[][][] } | null | undefined} bbox
 */
function flyToBBox(viewer, bbox) {
  if (!bbox || !bbox.coordinates || !bbox.coordinates[0]) return;
  const ring = bbox.coordinates[0];
  if (ring.length < 3) return;
  let west = Infinity, south = Infinity, east = -Infinity, north = -Infinity;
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

/**
 * 멀티 뷰어 페이지. WMTS / Terrain / 3DTiles 를 단일 Cesium.Viewer 에 합성해 표시한다.
 */
export function MultiViewer() {
  const { data: allTilesets = [], isLoading } = useQuery({
    queryKey: ['tilesets'],
    queryFn: listTilesets,
  });

  // status === 'done' 만 필터링 후 tile_type 별 분류
  const doneTilesets = allTilesets.filter((t) => t.status === 'done');

  const wmtsOptions = doneTilesets.filter((t) => t.tile_type === 'wmts');
  const terrainOptions = doneTilesets.filter((t) => t.tile_type === 'terrain');
  const dtOptions = doneTilesets.filter(
    (t) => t.tile_type === '3dtiles_mago' || t.tile_type === '3dtiles_pg2b3dm',
  );

  // 셀렉터 값 ('' = 없음)
  const [wmtsId, setWmtsId] = useState('');
  const [terrainId, setTerrainId] = useState('');
  const [dtId, setDtId] = useState('');

  // Cesium viewer 마운트 여부 제어 — "합성 보기" 클릭 시 true
  const [viewerKey, setViewerKey] = useState(null);
  const [compositeConfig, setCompositeConfig] = useState(null);

  const selectionCount = [wmtsId, terrainId, dtId].filter(Boolean).length;

  const handleCompose = () => {
    const wmts = wmtsId ? doneTilesets.find((t) => t.id === wmtsId) : null;
    const terrain = terrainId ? doneTilesets.find((t) => t.id === terrainId) : null;
    const dt = dtId ? doneTilesets.find((t) => t.id === dtId) : null;
    setCompositeConfig({ wmts, terrain, dt });
    setViewerKey(Date.now()); // 키 변경 → 기존 뷰어 unmount + 재생성
  };

  return (
    <>
      <NavBar subTitle="멀티 뷰어" />

      <div className="multi-viewer-shell">
        {/* 좌측 — 셀렉터 패널 */}
        <aside className="multi-viewer-panel">
          <div className="multi-viewer-panel__inner">
            <p className="multi-viewer-panel__desc">
              완료된 타일셋을 각 유형별로 선택해 하나의 Cesium 뷰어에서 합성해 확인합니다.
            </p>

            {isLoading ? (
              <div className="inline-msg inline-msg--muted">타일셋 목록 로드 중…</div>
            ) : (
              <div className="multi-viewer-selectors">
                <Card>
                  <Field label="WMTS (래스터 2D)" htmlFor="mv-wmts">
                    <Select
                      id="mv-wmts"
                      value={wmtsId}
                      onChange={(e) => setWmtsId(e.target.value)}
                    >
                      <option value="">(없음)</option>
                      {wmtsOptions.map((t) => (
                        <option key={t.id} value={t.id}>{t.name}</option>
                      ))}
                    </Select>
                  </Field>
                </Card>

                <Card>
                  <Field label="Terrain (지형 3D)" htmlFor="mv-terrain">
                    <Select
                      id="mv-terrain"
                      value={terrainId}
                      onChange={(e) => setTerrainId(e.target.value)}
                    >
                      <option value="">(없음)</option>
                      {terrainOptions.map((t) => (
                        <option key={t.id} value={t.id}>{t.name}</option>
                      ))}
                    </Select>
                  </Field>
                </Card>

                <Card>
                  <Field label="3D Tiles (mago / pg2b3dm)" htmlFor="mv-3dtiles">
                    <Select
                      id="mv-3dtiles"
                      value={dtId}
                      onChange={(e) => setDtId(e.target.value)}
                    >
                      <option value="">(없음)</option>
                      {dtOptions.map((t) => (
                        <option key={t.id} value={t.id}>{t.name}</option>
                      ))}
                    </Select>
                  </Field>
                </Card>

                {selectionCount === 0 && (
                  <div className="inline-msg inline-msg--muted">
                    최소 1개 이상 선택하세요.
                  </div>
                )}

                <Button
                  variant="primary"
                  size="md"
                  disabled={selectionCount === 0}
                  onClick={handleCompose}
                >
                  합성 보기
                </Button>
              </div>
            )}
          </div>
        </aside>

        {/* 우측 — Cesium 영역 */}
        <div className="multi-viewer-canvas">
          {!compositeConfig ? (
            <div className="multi-viewer-placeholder">
              <span>좌측에서 타일셋을 선택하고 "합성 보기"를 클릭하세요.</span>
            </div>
          ) : (
            <CompositeViewer
              key={viewerKey}
              config={compositeConfig}
            />
          )}
        </div>
      </div>
    </>
  );
}

/**
 * 합성 Cesium 뷰어.
 *
 * @param {{
 *   config: {
 *     wmts: import('../api/tilesets').TilesetRead | null,
 *     terrain: import('../api/tilesets').TilesetRead | null,
 *     dt: import('../api/tilesets').TilesetRead | null,
 *   }
 * }} props
 */
function CompositeViewer({ config }) {
  const containerRef = useRef(null);
  const viewerRef = useRef(null);
  const [loadErrors, setLoadErrors] = useState([]);

  const addError = (msg) => setLoadErrors((prev) => [...prev, msg]);

  useEffect(() => {
    if (!containerRef.current) return;
    ensureIonToken();

    const has3d = !!config.dt;

    const viewer = new Cesium.Viewer(containerRef.current, {
      timeline: false,
      animation: false,
      infoBox: has3d,
      selectionIndicator: has3d,
    });
    viewerRef.current = viewer;

    const { wmts, terrain, dt } = config;

    // zoom 우선순위 추적 — 3DTiles > Terrain > WMTS
    let tileset3dRef = null;
    let terrainBBox = null;
    let wmtsBBox = null;

    const pendingZoom = { total: 0, done: 0 };

    const tryZoom = () => {
      pendingZoom.done += 1;
      if (pendingZoom.done < pendingZoom.total) return;
      // 모든 로드 완료 → zoom 우선순위 적용
      const v = viewerRef.current;
      if (!v || v.isDestroyed()) return;
      if (tileset3dRef) {
        v.zoomTo(tileset3dRef).catch(() => {});
      } else if (terrainBBox) {
        flyToBBox(v, terrainBBox);
      } else if (wmtsBBox) {
        flyToBBox(v, wmtsBBox);
      }
    };

    // ── WMTS ──
    if (wmts) {
      pendingZoom.total += 1;
      wmtsBBox = wmts.bbox;
      try {
        const provider = new Cesium.UrlTemplateImageryProvider({
          url: `${API_BASE}/tiles/${wmts.id}/{z}/{x}/{y}.png`,
          minimumLevel: wmts.zoom_min ?? 0,
          maximumLevel: wmts.zoom_max ?? 18,
        });
        viewer.imageryLayers.addImageryProvider(provider);
        tryZoom();
      } catch (err) {
        console.error('[MultiViewer] WMTS load error', err);
        addError(`WMTS "${wmts.name}" 로드 실패`);
        tryZoom();
      }
    }

    // ── Terrain ──
    if (terrain) {
      pendingZoom.total += 1;
      terrainBBox = terrain.bbox;
      Cesium.CesiumTerrainProvider.fromUrl(`${API_BASE}/tiles/${terrain.id}`, {
        requestVertexNormals: true,
      })
        .then((provider) => {
          if (!viewerRef.current || viewerRef.current.isDestroyed()) return;
          viewerRef.current.terrainProvider = provider;
          tryZoom();
        })
        .catch((err) => {
          console.error('[MultiViewer] Terrain load error', err);
          addError(`Terrain "${terrain.name}" 로드 실패`);
          if (viewerRef.current && !viewerRef.current.isDestroyed()) tryZoom();
        });
    }

    // ── 3DTiles ──
    if (dt) {
      pendingZoom.total += 1;
      Cesium.Cesium3DTileset.fromUrl(`${API_BASE}/tiles/${dt.id}/tileset.json`)
        .then((ts) => {
          if (!viewerRef.current || viewerRef.current.isDestroyed()) return;
          viewerRef.current.scene.primitives.add(ts);
          tileset3dRef = ts;
          tryZoom();
        })
        .catch((err) => {
          console.error('[MultiViewer] 3DTiles load error', err);
          addError(`3D Tiles "${dt.name}" 로드 실패`);
          if (viewerRef.current && !viewerRef.current.isDestroyed()) tryZoom();
        });
    }

    // 아무것도 선택 안 됐을 때 대비 (버튼 비활성화로 막지만 방어용)
    if (pendingZoom.total === 0) {
      // nothing to load
    }

    return () => {
      if (viewerRef.current && !viewerRef.current.isDestroyed()) {
        viewerRef.current.destroy();
      }
      viewerRef.current = null;
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div style={{ position: 'relative', width: '100%', height: '100%' }}>
      <div ref={containerRef} style={{ width: '100%', height: '100%' }} />
      {loadErrors.length > 0 && (
        <div className="multi-viewer-errors">
          {loadErrors.map((msg, i) => (
            <div key={i} className="inline-msg inline-msg--error">{msg}</div>
          ))}
        </div>
      )}
    </div>
  );
}
