import { describe, it, expect, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { MockApiClient } from '../api/apiClient';
import { useSession } from '../hooks/useSession';

describe('useSession backend integration', () => {
  it('shares one pending creation and uses the backend session ID', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ session_id: 'server-session-1', state: 'created', created_at: 'now', metadata: {}, events_count: 1 }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ session_id: 'server-session-1', state: 'active' }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ session_id: 'server-session-1', state: 'active', created_at: 'now', metadata: {}, events_count: 1 }) });
    vi.stubGlobal('fetch', fetchMock);
    const client = new MockApiClient({ mockMode: false, baseUrl: 'http://localhost:8000' });
    const { result } = renderHook(() => useSession('local-placeholder', client));
    let ids: string[] = [];
    await act(async () => { ids = await Promise.all([result.current.ensureSession(), result.current.ensureSession()]); });
    await waitFor(() => expect(result.current.sessionId).toBe('server-session-1'));
    expect(ids).toEqual(['server-session-1', 'server-session-1']);
    expect(fetchMock).toHaveBeenCalledTimes(2); // one create and one activate
    await act(async () => { await result.current.ensureSession(); });
    expect(fetchMock).toHaveBeenCalledTimes(3); // verifies and reuses, without creating a duplicate
    vi.unstubAllGlobals();
  });
});
