import { BrowserRouter, Routes, Route, Link } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { TilesetList } from './pages/TilesetList';
import { Upload } from './pages/Upload';
import { Viewer } from './pages/Viewer';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <nav style={navStyle}>
          <Link to="/" style={linkStyle}>타일셋 목록</Link>
          <Link to="/upload" style={linkStyle}>업로드</Link>
        </nav>
        <main style={{ padding: '16px' }}>
          <Routes>
            <Route path="/" element={<TilesetList />} />
            <Route path="/upload" element={<Upload />} />
            <Route path="/viewer/:id" element={<Viewer />} />
          </Routes>
        </main>
      </BrowserRouter>
    </QueryClientProvider>
  );
}

const navStyle = {
  display: 'flex',
  gap: '16px',
  padding: '12px 16px',
  borderBottom: '1px solid #ddd',
  background: '#fafafa',
};

const linkStyle = {
  textDecoration: 'none',
  color: '#0366d6',
  fontWeight: 500,
};
