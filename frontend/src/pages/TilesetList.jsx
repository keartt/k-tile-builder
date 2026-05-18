import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { listTilesets } from '../api/tilesets';

export function TilesetList() {
  const { data, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ['tilesets'],
    queryFn: listTilesets,
  });

  return (
    <section>
      <header style={headerStyle}>
        <h1 style={{ margin: 0 }}>타일셋 목록</h1>
        <button onClick={() => refetch()} disabled={isFetching} style={buttonStyle}>
          {isFetching ? '불러오는 중...' : '새로고침'}
        </button>
      </header>

      {isLoading && <p>로딩 중...</p>}

      {isError && (
        <p style={{ color: '#c00' }}>
          목록을 불러오지 못했습니다: {error.message}
        </p>
      )}

      {data && data.length === 0 && <p>타일셋이 없습니다.</p>}

      {data && data.length > 0 && (
        <table style={tableStyle}>
          <thead>
            <tr>
              <th style={thStyle}>이름</th>
              <th style={thStyle}>유형</th>
              <th style={thStyle}>상태</th>
              <th style={thStyle}>생성일</th>
              <th style={thStyle}>액션</th>
            </tr>
          </thead>
          <tbody>
            {data.map((t) => (
              <tr key={t.id}>
                <td style={tdStyle}>{t.name}</td>
                <td style={tdStyle}>{t.tile_type}</td>
                <td style={tdStyle}>{t.status}</td>
                <td style={tdStyle}>{t.created_at}</td>
                <td style={tdStyle}>
                  <Link to={`/viewer/${t.id}`}>뷰어 열기</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

const headerStyle = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  marginBottom: '16px',
};

const buttonStyle = {
  padding: '6px 12px',
  cursor: 'pointer',
};

const tableStyle = {
  width: '100%',
  borderCollapse: 'collapse',
};

const thStyle = {
  textAlign: 'left',
  padding: '8px',
  borderBottom: '2px solid #ddd',
  background: '#f5f5f5',
};

const tdStyle = {
  padding: '8px',
  borderBottom: '1px solid #eee',
};
