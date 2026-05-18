import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate } from 'react-router-dom';
import { listTilesets } from '../api/tilesets';
import { NavBar } from '../components/ui/NavBar';
import { Card } from '../components/ui/Card';
import { Button } from '../components/ui/Button';
import { StatusBadge } from '../components/ui/StatusBadge';
import { TypeBadge } from '../components/ui/TypeBadge';
import './TilesetList.css';

export function TilesetList() {
  const navigate = useNavigate();
  const { data, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ['tilesets'],
    queryFn: listTilesets,
  });

  return (
    <>
      <NavBar
        subTitle="타일셋"
        subMeta={data ? `${data.length}개` : null}
        subActions={
          <>
            <Button variant="ghost" size="md" onClick={() => refetch()} disabled={isFetching}>
              {isFetching ? '불러오는 중…' : '새로고침'}
            </Button>
            <Button variant="primary" size="md" onClick={() => navigate('/upload')}>
              새 타일 빌드
            </Button>
          </>
        }
      />

      <main className="page-main">
        {isLoading && <TilesetGridSkeleton />}

        {isError && (
          <div className="inline-msg inline-msg--error" role="alert">
            목록을 불러오지 못했습니다: {error?.message ?? '알 수 없음'}
          </div>
        )}

        {data && data.length === 0 && <EmptyState />}

        {data && data.length > 0 && (
          <div className="tileset-grid">
            {data.map((t) => (
              <TilesetCard key={t.id} tileset={t} />
            ))}
          </div>
        )}
      </main>
    </>
  );
}

function TilesetCard({ tileset }) {
  return (
    <Card className="tileset-card">
      <div className="tileset-card__header">
        <h3 className="tileset-card__name" title={tileset.name}>{tileset.name}</h3>
        <StatusBadge status={tileset.status} />
      </div>
      <div className="tileset-card__meta">
        <TypeBadge type={tileset.tile_type} />
        <span className="tileset-card__date">{formatDate(tileset.created_at)}</span>
      </div>
      <div className="tileset-card__footer">
        <Link to={`/viewer/${tileset.id}`} className="tileset-card__link">
          뷰어 열기 →
        </Link>
      </div>
    </Card>
  );
}

function EmptyState() {
  return (
    <div className="empty-state">
      <div className="empty-state__headline">아직 빌드된 타일이 없습니다</div>
      <div className="empty-state__body">
        원천 공간정보 데이터를 업로드해 Cesium 타일을 자동 생성하세요. WMTS,
        Terrain, 3D Tiles 4종 파이프라인을 지원합니다.
      </div>
      <Link to="/upload" style={{ display: 'inline-flex' }}>
        <Button variant="primary" size="md" type="button">첫 타일을 빌드하세요</Button>
      </Link>
    </div>
  );
}

function TilesetGridSkeleton() {
  return (
    <div className="tileset-grid" aria-busy="true">
      {Array.from({ length: 6 }).map((_, i) => (
        <div key={i} className="tileset-skeleton" />
      ))}
    </div>
  );
}

function formatDate(iso) {
  if (!iso) return '';
  // ISO 8601 → 한국어 표시 (yyyy.mm.dd HH:MM)
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
