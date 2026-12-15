import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('aws-amplify/auth', () => ({
    fetchAuthSession: vi.fn(async () => ({
        tokens: { idToken: { toString: () => 'test-token' } },
    })),
}));

vi.mock('../config', () => ({
    default: { API_BASE_URL: 'https://api.example.test' },
}));

import { client } from '../api/client';
import { clearCache, peek } from '../api/queryCache';

function mockResponse({ ok = true, status = 200, etag = null, body }) {
    const raw = body === undefined ? '' : JSON.stringify(body);
    return {
        ok,
        status,
        headers: { get: (n) => (n.toLowerCase() === 'etag' ? etag : null) },
        json: async () => {
            if (body === undefined) throw new Error('empty body');
            return body;
        },
        text: async () => raw,
    };
}

describe('client GET If-None-Match', () => {
    beforeEach(() => {
        clearCache();
        vi.stubGlobal('fetch', vi.fn());
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        vi.clearAllMocks();
        clearCache();
    });

    it('sends If-None-Match on revalidation and keeps data on 304', async () => {
        fetch
            .mockResolvedValueOnce(mockResponse({ etag: '"v1"', body: [{ id: 'c1' }] }))
            .mockResolvedValueOnce(mockResponse({
                ok: false,
                status: 304,
                etag: '"v1"',
            }));

        await expect(client.get('/connections', { fresh: true })).resolves.toEqual([{ id: 'c1' }]);
        expect(peek('/connections').etag).toBe('"v1"');

        await expect(client.get('/connections', { fresh: true })).resolves.toEqual([{ id: 'c1' }]);
        expect(fetch).toHaveBeenCalledTimes(2);
        const secondHeaders = fetch.mock.calls[1][1].headers;
        expect(secondHeaders['If-None-Match']).toBe('"v1"');
        expect(fetch.mock.calls[0][1].cache).toBe('no-store');
        expect(fetch.mock.calls[1][1].cache).toBe('no-store');
    });

    it('retries a 304 with no in-memory copy without If-None-Match', async () => {
        fetch
            .mockResolvedValueOnce(mockResponse({
                ok: false,
                status: 304,
                etag: '"v1"',
            }))
            .mockResolvedValueOnce(mockResponse({
                etag: '"v1"',
                body: [{ id: 'iam-1', name: 'Root MFA' }],
            }));

        await expect(client.get('/settings', { fresh: true })).resolves.toEqual([
            { id: 'iam-1', name: 'Root MFA' },
        ]);
        expect(fetch).toHaveBeenCalledTimes(2);
        expect(fetch.mock.calls[0][1].headers['If-None-Match']).toBeUndefined();
        expect(fetch.mock.calls[1][1].headers['If-None-Match']).toBeUndefined();
        expect(fetch.mock.calls[1][1].cache).toBe('no-store');
    });

    it('retries an empty 200 body as a full fetch', async () => {
        fetch
            .mockResolvedValueOnce(mockResponse({
                etag: '"v1"',
            }))
            .mockResolvedValueOnce(mockResponse({
                etag: '"v1"',
                body: [{ id: 'iam-1' }],
            }));

        await expect(client.get('/settings', { fresh: true })).resolves.toEqual([{ id: 'iam-1' }]);
        expect(fetch).toHaveBeenCalledTimes(2);
        expect(fetch.mock.calls[1][1].headers['If-None-Match']).toBeUndefined();
    });
});
