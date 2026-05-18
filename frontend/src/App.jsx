import { BrowserRouter, Routes, Route } from 'react-router-dom';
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
        <div className="page-shell">
          <Routes>
            <Route path="/" element={<TilesetList />} />
            <Route path="/upload" element={<Upload />} />
            <Route path="/viewer/:id" element={<Viewer />} />
          </Routes>
        </div>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
