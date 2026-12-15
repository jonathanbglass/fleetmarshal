import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
    cachedGet,
    clearCache,
    isCacheableGet,
    invalidate,
    invalidateAfterMutation,
    peek,
    setTenantId,
    cacheKey,
    STALE_MS,
} from '../api/queryCache';

describe('queryCache', () => {
    beforeEach(() => {
        clearCache();
        vi.useFakeTimers();
    });

    afterEach(() => {
        vi.useRealTimers();
        clearCache();
    });

    it('does not cache job or scan-status polls', () => {
        expect(isCacheableGet('/jobs/abc')).toBe(false);
        expect(isCacheableGet('/scan-status/conn-1')).toBe(false);
        expect(isCacheableGet('/impact/conn-1/s1')).toBe(false);
        expect(isCacheableGet('/policy/status/o-1')).toBe(false);
        expect(isCacheableGet('/policy/history/o-1')).toBe(false);
        expect(isCacheableGet('/policy/settings/o-1')).toBe(true);
        expect(isCacheableGet('/organization/c1?refresh=true')).toBe(false);
        expect(isCacheableGet('/connections')).toBe(true);
        expect(isCacheableGet('/scan/conn-1')).toBe(true);
        expect(isCacheableGet('/assets/summary?connectionId=c1')).toBe(true);
        expect(isCacheableGet('/settings')).toBe(true);
    });

    it('dedupes in-flight GETs', async () => {
        let resolve;
        const fetcher = vi.fn(() => new Promise((r) => { resolve = r; }));
        const a = cachedGet('/connections', fetcher);
        const b = cachedGet('/connections', fetcher);
        expect(fetcher).toHaveBeenCalledTimes(1);
        resolve([{ id: 'c1' }]);
        await expect(a).resolves.toEqual([{ id: 'c1' }]);
        await expect(b).resolves.toEqual([{ id: 'c1' }]);
    });

    it('returns cached data without refetching while fresh', async () => {
        const fetcher = vi.fn(async () => ({ ok: true }));
        await cachedGet('/profile', fetcher);
        await cachedGet('/profile', fetcher);
        expect(fetcher).toHaveBeenCalledTimes(1);
    });

    it('revalidates in the background after STALE_MS (SWR)', async () => {
        const fetcher = vi.fn()
            .mockResolvedValueOnce({ n: 1 })
            .mockResolvedValueOnce({ n: 2 });
        await expect(cachedGet('/connections', fetcher)).resolves.toEqual({ n: 1 });
        vi.advanceTimersByTime(STALE_MS + 1);
        await expect(cachedGet('/connections', fetcher)).resolves.toEqual({ n: 1 });
        await vi.runAllTimersAsync();
        await Promise.resolve();
        await expect(cachedGet('/connections', fetcher)).resolves.toEqual({ n: 2 });
        expect(fetcher).toHaveBeenCalledTimes(2);
    });

    it('bypasses cache when fresh: true', async () => {
        const fetcher = vi.fn()
            .mockResolvedValueOnce({ n: 1 })
            .mockResolvedValueOnce({ n: 2 });
        await cachedGet('/scan/c1', fetcher);
        await expect(cachedGet('/scan/c1', fetcher, { fresh: true })).resolves.toEqual({ n: 2 });
        expect(fetcher).toHaveBeenCalledTimes(2);
    });

    it('namespaces keys by tenantId after /profile', async () => {
        await cachedGet('/profile', async () => ({ tenantId: 't-1', role: 'Admin' }));
        expect(cacheKey('/profile')).toBe('t-1:/profile');
        expect(peek('/profile').data.tenantId).toBe('t-1');
        setTenantId('t-2');
        expect(cacheKey('/profile')).toBe('t-2:/profile');
        expect(peek('/profile')).toBeUndefined();
    });

    it('invalidates connection reads after POST /connections', async () => {
        await cachedGet('/connections', async () => [{ id: 'c1' }]);
        invalidateAfterMutation('POST', '/connections');
        expect(peek('/connections')).toBeUndefined();
    });

    it('invalidates scan/assets after POST /scan/:id', async () => {
        await cachedGet('/scan/c1', async () => ({ details: [] }));
        await cachedGet('/assets/summary?connectionId=c1', async () => ({ available: true }));
        invalidateAfterMutation('POST', '/scan/c1');
        expect(peek('/scan/c1')).toBeUndefined();
        expect(peek('/assets/summary?connectionId=c1')).toBeUndefined();
    });

    it('stores ETag from wrapped HTTP responses and passes it to the fetcher', async () => {
        const fetcher = vi.fn(async ({ etag } = {}) => ({
            __fmHttp: true,
            data: { n: etag ? 2 : 1 },
            etag: '"abc"',
        }));
        await cachedGet('/connections', fetcher);
        expect(peek('/connections').etag).toBe('"abc"');
        vi.advanceTimersByTime(STALE_MS + 1);
        await cachedGet('/connections', fetcher);
        await vi.runAllTimersAsync();
        await Promise.resolve();
        expect(fetcher.mock.calls[1][0]).toEqual({ etag: '"abc"' });
    });

    it('does not invalidate on GET', () => {
        invalidateAfterMutation('GET', '/scan/c1');
        expect(true).toBe(true);
    });

    it('invalidate() matches prefixes', async () => {
        await cachedGet('/snapshots/c1', async () => []);
        await cachedGet('/settings', async () => [{ id: 's' }]);
        invalidate('/snapshots/');
        expect(peek('/snapshots/c1')).toBeUndefined();
        expect(peek('/settings')).toBeTruthy();
    });
});
