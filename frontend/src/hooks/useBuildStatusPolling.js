import { useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getTilesetStatus } from '../api/tilesets';

/**
 * 빌드 상태를 지수 백오프로 폴링한다.
 * - 시작 간격 2s, 각 폴 후 1.5배 증가, 상한 10s.
 * - status가 'done' 또는 'failed'면 폴링 종료.
 *
 * @param {string | undefined} id
 * @returns {{
 *   status: import('../api/tilesets').Status | null,
 *   updated_at: string | null,
 *   error_message: string | null,
 *   isLoading: boolean,
 *   isError: boolean,
 * }}
 */
export function useBuildStatusPolling(id) {
  // delay는 컴포넌트 리렌더와 무관하게 누적되어야 하므로 ref 보관.
  const delayRef = useRef(2000);

  const query = useQuery({
    queryKey: ['tileset-status', id],
    queryFn: async () => {
      const data = await getTilesetStatus(id);
      // 다음 폴링 간격: 현재 값 * 1.5, 상한 10s.
      delayRef.current = Math.min(delayRef.current * 1.5, 10000);
      return data;
    },
    enabled: !!id,
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return 2000;
      if (data.status === 'done' || data.status === 'failed') return false;
      return delayRef.current;
    },
    refetchIntervalInBackground: true,
  });

  return {
    status: query.data?.status ?? null,
    updated_at: query.data?.updated_at ?? null,
    error_message: query.data?.error_message ?? null,
    isLoading: query.isLoading,
    isError: query.isError,
  };
}
