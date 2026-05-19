import { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { deleteTileset, getTileset } from '../api/tilesets';
import { useBuildStatusPolling } from '../hooks/useBuildStatusPolling';
import { CesiumViewer } from '../components/CesiumViewer';
import { BuildLogStream } from '../components/BuildLogStream';
import { NavBar } from '../components/ui/NavBar';
import { Button } from '../components/ui/Button';
import { StatusBadge } from '../components/ui/StatusBadge';
import { TypeBadge } from '../components/ui/TypeBadge';
import { Dialog } from '../components/ui/Dialog';
import './Viewer.css';

export function Viewer() {
  const { id } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const polling = useBuildStatusPolling(id);
  const { status, error_message } = polling;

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

  const [confirmOpen, setConfirmOpen] = useState(false);
  const deleteMutation = useMutation({
    mutationFn: () => deleteTileset(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tilesets'] });
      navigate('/');
    },
  });

  // ------ early returns ------
  if (!id) {
    return (
      <>
        <NavBar subTitle="뷰어" />
        <main className="page-main">
          <div className="inline-msg inline-msg--error">id가 지정되지 않았습니다.</div>
        </main>
      </>
    );
  }

  if (isTilesetError) {
    return (
      <>
        <NavBar subTitle="뷰어" />
        <main className="page-main">
          <div className="inline-msg inline-msg--error">
            타일셋을 불러오지 못했습니다: {tilesetError?.message ?? '알 수 없음'}
          </div>
        </main>
      </>
    );
  }

  if (!tileset || isTilesetLoading) {
    return (
      <>
        <NavBar subTitle="뷰어" />
        <main className="page-main">
          <p>메타데이터 로딩 중…</p>
        </main>
      </>
    );
  }

  const effectiveStatus = status ?? tileset.status;

  return (
    <>
      <NavBar
        subTitle={tileset.name}
        subMeta={<TypeBadge type={tileset.tile_type} />}
        subActions={
          <>
            <StatusBadge status={effectiveStatus} />
            <Button variant="ghost" size="md" onClick={() => navigate('/')}>
              목록으로
            </Button>
            <Button variant="danger" size="md" onClick={() => setConfirmOpen(true)}>
              삭제
            </Button>
          </>
        }
      />

      {effectiveStatus === 'failed' ? (
        <FailedView tileset={tileset} errorMessage={error_message ?? tileset.error_message} />
      ) : effectiveStatus === 'done' ? (
        <ViewerLayout tileset={tileset} />
      ) : (
        <BuildingView tileset={tileset} />
      )}

      <Dialog
        open={confirmOpen}
        title="타일셋을 삭제할까요?"
        onClose={() => setConfirmOpen(false)}
        actions={
          <>
            <Button variant="ghost" size="md" onClick={() => setConfirmOpen(false)}>
              취소
            </Button>
            <Button
              variant="danger"
              size="md"
              onClick={() => deleteMutation.mutate()}
              disabled={deleteMutation.isPending}
            >
              {deleteMutation.isPending ? '삭제 중…' : '삭제'}
            </Button>
          </>
        }
      >
        <p>
          <strong>{tileset.name}</strong> 의 DB row 와 산출 파일이 모두 제거됩니다.
          이 작업은 되돌릴 수 없습니다.
        </p>
        {deleteMutation.isError && (
          <div className="inline-msg inline-msg--error" style={{ marginTop: 'var(--space-sm)' }}>
            삭제 실패: {deleteMutation.error?.message ?? '알 수 없음'}
          </div>
        )}
      </Dialog>
    </>
  );
}

function ViewerLayout({ tileset }) {
  return (
    <div className="viewer-layout">
      <aside className="viewer-aside">
        <MetadataPanel tileset={tileset} />
      </aside>
      <div className="viewer-main">
        <div className="viewer-canvas">
          <CesiumViewer tileset={tileset} />
        </div>
      </div>
    </div>
  );
}

/**
 * 빌드 중 뷰 — BuildLogStream + 폴링 안전망.
 * SSE complete 이벤트(ok=true) 수신 시 query invalidate → done 상태로 자동 전환.
 *
 * @param {{ tileset: import('../api/tilesets').TilesetRead }} props
 */
function BuildingView({ tileset }) {
  const queryClient = useQueryClient();

  const handleComplete = (ok) => {
    if (ok) {
      // tileset 데이터 무효화 → 뷰어 자동 전환
      queryClient.invalidateQueries({ queryKey: ['tileset', tileset.id] });
      queryClient.invalidateQueries({ queryKey: ['tileset-status', tileset.id] });
    }
  };

  return (
    <main className="page-main">
      <div className="inline-msg inline-msg--info" style={{ marginBottom: 'var(--space-md)' }}>
        빌드 중입니다. SSE 로그를 수신하며, 완료 시 Cesium 뷰어로 자동 전환됩니다.
      </div>
      <div style={{ marginBottom: 'var(--space-md)' }}>
        <BuildLogStream tilesetId={tileset.id} onComplete={handleComplete} />
      </div>
      <MetadataPanel tileset={tileset} />
    </main>
  );
}

function FailedView({ tileset, errorMessage }) {
  return (
    <main className="page-main">
      <div className="inline-msg inline-msg--error" style={{ marginBottom: 'var(--space-md)' }}>
        빌드에 실패했습니다. 원천 데이터 또는 좌표계 설정을 확인 후 다시 업로드해 주세요.
      </div>
      {errorMessage && (
        <details className="error-details" open style={{ marginBottom: 'var(--space-md)' }}>
          <summary>error_message</summary>
          <pre>{errorMessage}</pre>
        </details>
      )}
      <MetadataPanel tileset={tileset} />
    </main>
  );
}

function MetadataPanel({ tileset }) {
  return (
    <>
      <section className="meta-section">
        <div className="meta-section__title">메타데이터</div>
        <dl className="meta-list">
          <dt>id</dt><dd>{tileset.id}</dd>
          <dt>tile_type</dt><dd>{tileset.tile_type}</dd>
          <dt>status</dt><dd>{tileset.status}</dd>
          <dt>source_crs</dt><dd>{tileset.source_crs ?? '-'}</dd>
          <dt>output_crs</dt><dd>{tileset.output_crs}</dd>
          <dt>zoom_min</dt><dd>{tileset.zoom_min ?? '-'}</dd>
          <dt>zoom_max</dt><dd>{tileset.zoom_max ?? '-'}</dd>
          <dt>created_at</dt><dd>{tileset.created_at}</dd>
          <dt>updated_at</dt><dd>{tileset.updated_at}</dd>
          <dt>description</dt><dd>{tileset.description ?? '-'}</dd>
        </dl>
      </section>

      {tileset.bbox && (
        <section className="meta-section">
          <div className="meta-section__title">bbox</div>
          <pre className="build-params">{JSON.stringify(tileset.bbox, null, 2)}</pre>
        </section>
      )}

      {tileset.build_params && (
        <section className="meta-section">
          <div className="meta-section__title">build_params</div>
          <pre className="build-params">{JSON.stringify(tileset.build_params, null, 2)}</pre>
        </section>
      )}
    </>
  );
}
