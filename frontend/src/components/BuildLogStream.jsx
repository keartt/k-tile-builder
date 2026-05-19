import { useEffect, useRef, useState, useCallback } from 'react';
import { StatusBadge } from './ui/StatusBadge';
import './BuildLogStream.css';

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000';

/**
 * stage 식별자 → 한글 라벨 매핑.
 * @type {Record<string, string>}
 */
const STAGE_LABELS = {
  build_init: '초기화',
  build_finalize: '메타데이터 추출',
  wmts_gdal2tiles: 'WMTS — gdal2tiles',
  terrain_pass1: 'Terrain — pass 1',
  terrain_pass2: 'Terrain — pass 2',
  terrain_layer_patch: 'Terrain — layer.json patch',
  mago_unpack: 'mago — 입력 압축 해제',
  mago_shp_to_geojson: 'mago — SHP→GeoJSON',
  mago_tiler: 'mago — 3D Tiler',
  pg2b3dm_shp_to_postgis: 'pg2b3dm — PostGIS 적재',
  pg2b3dm_extrude: 'pg2b3dm — extrude (SFCGAL)',
  pg2b3dm_tiler: 'pg2b3dm — 3D Tiler',
  pg2b3dm_cleanup: 'pg2b3dm — stage 정리',
};

function stageLabel(id) {
  return STAGE_LABELS[id] ?? id;
}

/**
 * 라이브 빌드 로그 패널. EventSource로 SSE 스트림을 수신한다.
 *
 * @param {{
 *   tilesetId: string,
 *   onComplete?: (ok: boolean) => void,
 *   onError?: (text: string) => void,
 * }} props
 */
export function BuildLogStream({ tilesetId, onComplete, onError }) {
  /** @type {[string[], React.Dispatch<React.SetStateAction<string[]>>]} */
  const [stages, setStages] = useState([]);

  /** @type {[Map<string, string[]>, React.Dispatch<React.SetStateAction<Map<string, string[]>>>]} */
  const [linesByStage, setLinesByStage] = useState(new Map());

  /** @type {[Map<string, number>, React.Dispatch<React.SetStateAction<Map<string, number>>>]} */
  const [progressByStage, setProgressByStage] = useState(new Map());

  const [currentStage, setCurrentStage] = useState(null);
  const [done, setDone] = useState(false);
  const [ok, setOk] = useState(false);
  const [errorText, setErrorText] = useState(null);

  // auto-scroll toggle
  const [autoScroll, setAutoScroll] = useState(true);

  // 현재 stage별 pre refs (스크롤용)
  const preRefs = useRef({});

  // 재연결 시 reset용 — EventSource 연결마다 state 초기화
  const resetState = useCallback(() => {
    setStages([]);
    setLinesByStage(new Map());
    setProgressByStage(new Map());
    setCurrentStage(null);
    setDone(false);
    setOk(false);
    setErrorText(null);
  }, []);

  useEffect(() => {
    if (!tilesetId) return;

    const url = `${API_BASE}/api/tilesets/${tilesetId}/logs/stream`;
    const es = new EventSource(url);

    // 새 연결마다 상태 초기화 (backfill 중복 방지)
    resetState();

    es.addEventListener('stage', (e) => {
      const data = JSON.parse(e.data);
      const sid = data.stage;
      setCurrentStage(sid);
      setStages((prev) => {
        if (prev.includes(sid)) return prev;
        return [...prev, sid];
      });
      setLinesByStage((prev) => {
        const next = new Map(prev);
        if (!next.has(sid)) next.set(sid, []);
        return next;
      });
    });

    es.addEventListener('line', (e) => {
      const data = JSON.parse(e.data);
      const sid = data.stage;
      setLinesByStage((prev) => {
        const next = new Map(prev);
        const lines = next.get(sid) ?? [];
        next.set(sid, [...lines, data.text]);
        return next;
      });
    });

    es.addEventListener('progress', (e) => {
      const data = JSON.parse(e.data);
      const sid = data.stage;
      setProgressByStage((prev) => {
        const next = new Map(prev);
        next.set(sid, data.percent);
        return next;
      });
    });

    es.addEventListener('complete', (e) => {
      const data = JSON.parse(e.data);
      setDone(true);
      setOk(data.ok);
      es.close();
      if (onComplete) onComplete(data.ok);
    });

    // 커스텀 error 이벤트 (서버 측 에러 라인)
    es.addEventListener('error', (e) => {
      // native EventSource error 와 구분: e.data 가 있으면 커스텀 에러
      if (e.data) {
        try {
          const data = JSON.parse(e.data);
          setErrorText(data.text ?? '빌드 중 오류가 발생했습니다.');
          if (onError) onError(data.text ?? '');
        } catch {
          setErrorText('빌드 중 오류가 발생했습니다.');
        }
        // contract §6.1 — backend 가 error event 후 SSE 종료한다. close() 가 없으면
        // EventSource 자동 재연결 → backfill 재생 → error 재수신 무한 루프.
        es.close();
      }
    });

    // native EventSource onerror (네트워크 단절 등)
    es.onerror = () => {
      if (es.readyState === EventSource.CLOSED) {
        // 완전 종료 — done 아닌 상태에서 닫히면 fallback 안내
        setErrorText((prev) =>
          prev ?? '연결이 끊겼습니다. 페이지를 새로고침하거나 잠시 후 다시 확인하세요.'
        );
      }
      // readyState === CONNECTING 이면 EventSource 가 자동 재연결 시도 중 — 무시.
    };

    return () => {
      es.close();
    };
  }, [tilesetId]); // eslint-disable-line react-hooks/exhaustive-deps

  // auto-scroll: line 추가될 때마다 현재 stage pre를 최하단으로
  useEffect(() => {
    if (!autoScroll || !currentStage) return;
    const el = preRefs.current[currentStage];
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [linesByStage, autoScroll, currentStage]);

  return (
    <div className="build-log-stream">
      {/* 상단 상태 배지 */}
      <div className="build-log-stream__header">
        <span className="build-log-stream__title">빌드 로그</span>
        {done ? (
          <StatusBadge status={ok ? 'done' : 'failed'} />
        ) : (
          <StatusBadge status="building" />
        )}
        <label className="build-log-stream__autoscroll">
          <input
            type="checkbox"
            checked={autoScroll}
            onChange={(e) => setAutoScroll(e.target.checked)}
          />
          자동 스크롤
        </label>
      </div>

      {/* 에러 배너 */}
      {errorText && (
        <div className="inline-msg inline-msg--error build-log-stream__error" role="alert">
          {errorText}
        </div>
      )}

      {/* stage 섹션 목록 */}
      {stages.length === 0 && !done && !errorText && (
        <div className="inline-msg inline-msg--info">
          빌드 시작을 기다리는 중…
        </div>
      )}

      <div className="build-log-stream__stages">
        {stages.map((sid) => {
          const isActive = sid === currentStage && !done;
          const lines = linesByStage.get(sid) ?? [];
          const pct = progressByStage.get(sid);

          return (
            <StageSection
              key={sid}
              stageId={sid}
              label={stageLabel(sid)}
              lines={lines}
              percent={pct}
              isActive={isActive}
              preRef={(el) => { preRefs.current[sid] = el; }}
            />
          );
        })}
      </div>
    </div>
  );
}

/**
 * 개별 stage collapsible 섹션.
 *
 * @param {{
 *   stageId: string,
 *   label: string,
 *   lines: string[],
 *   percent: number | undefined,
 *   isActive: boolean,
 *   preRef: (el: HTMLPreElement | null) => void,
 * }} props
 */
function StageSection({ stageId, label, lines, percent, isActive, preRef }) {
  return (
    <details className="stage-section" open={isActive}>
      <summary className="stage-section__summary">
        <span className="stage-section__label">{label}</span>
        {percent !== undefined && (
          <span className="stage-section__pct-chip">
            {Math.round(percent * 100)}%
          </span>
        )}
        {isActive && (
          <span className="stage-section__active-dot" aria-label="진행 중" />
        )}
      </summary>

      {percent !== undefined && (
        <div className="stage-section__progress">
          <div className="stage-section__progress-bar" style={{ width: `${Math.round(percent * 100)}%` }} />
        </div>
      )}

      <pre
        className="stage-section__lines"
        ref={preRef}
        aria-label={`${label} 로그`}
      >
        {lines.length === 0
          ? <span className="stage-section__empty">로그 없음</span>
          : lines.join('\n')}
      </pre>
    </details>
  );
}
