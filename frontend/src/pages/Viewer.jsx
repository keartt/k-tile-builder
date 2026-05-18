import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { getTileset } from '../api/tilesets';
import { useBuildStatusPolling } from '../hooks/useBuildStatusPolling';
import { CesiumViewer } from '../components/CesiumViewer';
import { BuildStatusBadge } from '../components/BuildStatusBadge';

export function Viewer() {
  const { id } = useParams();

  const polling = useBuildStatusPolling(id);
  const { status, error_message } = polling;

  // 폴링 status가 바뀔 때마다 메타데이터를 재조회해 status/bbox 등을 최신화.
  const {
    data: tileset,
    isLoading: isTilesetLoading,
    isError: isTilesetError,
    error: tilesetError,
  } = useQuery({
    queryKey: ['tileset', id, status],
    queryFn: () => getTileset(id),
    enabled: !!id,
  });

  if (!id) {
    return <p style={errorStyle}>id가 지정되지 않았습니다.</p>;
  }

  if (isTilesetError) {
    return (
      <p style={errorStyle}>
        타일셋을 불러오지 못했습니다: {tilesetError?.message ?? '알 수 없음'}
      </p>
    );
  }

  if (!tileset || isTilesetLoading) {
    return <p>메타데이터 로딩 중...</p>;
  }

  if (status === 'failed') {
    return <FailedView tileset={tileset} errorMessage={error_message ?? tileset.error_message} />;
  }

  if (status === 'done') {
    return (
      <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
        <aside style={sidePanelStyle}>
          <MetadataSummary tileset={tileset} />
        </aside>
        <main style={{ flex: 1, minWidth: 0 }}>
          <CesiumViewer tileset={tileset} />
        </main>
      </div>
    );
  }

  // pending / building / null(첫 폴링 전)
  return (
    <section>
      <header style={headerStyle}>
        <h1 style={{ margin: 0 }}>{tileset.name}</h1>
        <BuildStatusBadge status={status ?? tileset.status} />
      </header>

      <p style={infoStyle}>
        빌드 중입니다... 상태를 자동으로 폴링합니다. 완료되면 Cesium 뷰어가 열립니다.
      </p>

      <MetadataSummary tileset={tileset} />
    </section>
  );
}

function FailedView({ tileset, errorMessage }) {
  return (
    <section>
      <header style={headerStyle}>
        <h1 style={{ margin: 0 }}>{tileset.name}</h1>
        <BuildStatusBadge status="failed" />
      </header>

      <p style={errorStyle}>
        빌드에 실패했습니다. 원천 데이터 또는 좌표계 설정을 확인 후 다시 업로드해 주세요.{' '}
        <Link to="/upload">새로 업로드</Link>
      </p>

      {errorMessage && (
        <details style={detailsStyle} open>
          <summary>error_message</summary>
          <pre style={preStyle}>{errorMessage}</pre>
        </details>
      )}

      <MetadataSummary tileset={tileset} />
    </section>
  );
}

function MetadataSummary({ tileset }) {
  return (
    <article style={metaStyle}>
      <h2 style={{ marginTop: 0, fontSize: 16 }}>메타데이터</h2>
      <dl style={dlStyle}>
        <dt>id</dt><dd style={ddStyle}>{tileset.id}</dd>
        <dt>tile_type</dt><dd style={ddStyle}>{tileset.tile_type}</dd>
        <dt>status</dt><dd style={ddStyle}>{tileset.status}</dd>
        <dt>source_crs</dt><dd style={ddStyle}>{tileset.source_crs ?? '-'}</dd>
        <dt>output_crs</dt><dd style={ddStyle}>{tileset.output_crs}</dd>
        <dt>zoom_min</dt><dd style={ddStyle}>{tileset.zoom_min ?? '-'}</dd>
        <dt>zoom_max</dt><dd style={ddStyle}>{tileset.zoom_max ?? '-'}</dd>
        <dt>created_at</dt><dd style={ddStyle}>{tileset.created_at}</dd>
        <dt>updated_at</dt><dd style={ddStyle}>{tileset.updated_at}</dd>
        <dt>description</dt><dd style={ddStyle}>{tileset.description ?? '-'}</dd>
      </dl>
    </article>
  );
}

const headerStyle = {
  display: 'flex',
  alignItems: 'center',
  gap: 12,
  marginBottom: 12,
};

const infoStyle = {
  padding: 12,
  background: '#e7f1fb',
  border: '1px solid #b8daff',
  borderRadius: 4,
};

const errorStyle = {
  padding: 12,
  background: '#fff1f0',
  border: '1px solid #ffa39e',
  borderRadius: 4,
  color: '#c00',
};

const detailsStyle = {
  marginTop: 12,
  padding: 8,
  border: '1px solid #ddd',
  borderRadius: 4,
};

const preStyle = {
  margin: 0,
  padding: 8,
  background: '#f6f8fa',
  borderRadius: 4,
  fontSize: 12,
  whiteSpace: 'pre-wrap',
  wordBreak: 'break-word',
  overflowX: 'auto',
};

const sidePanelStyle = {
  width: 260,
  flexShrink: 0,
};

const metaStyle = {
  marginTop: 12,
  padding: 12,
  border: '1px solid #ddd',
  borderRadius: 4,
  background: '#fff',
};

const dlStyle = {
  display: 'grid',
  gridTemplateColumns: '100px 1fr',
  gap: '4px 8px',
  margin: 0,
  fontSize: 13,
};

const ddStyle = {
  margin: 0,
  wordBreak: 'break-all',
};
