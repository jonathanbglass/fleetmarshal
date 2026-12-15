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

describe('client.delete', () => {
    beforeEach(() => {
        vi.stubGlobal('fetch', vi.fn());
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        vi.clearAllMocks();
    });

    it('treats 204 No Content as success without parsing JSON', async () => {
        fetch.mockResolvedValue({
            ok: true,
            status: 204,
            statusText: 'No Content',
            json: vi.fn(async () => {
                throw new SyntaxError('Unexpected end of JSON input');
            }),
            text: vi.fn(async () => ''),
        });

        await expect(client.delete('/connections/conn-1')).resolves.toBeNull();
        expect(fetch).toHaveBeenCalledWith(
            'https://api.example.test/connections/conn-1',
            expect.objectContaining({ method: 'DELETE' }),
        );
    });

    it('returns parsed JSON when DELETE includes a body', async () => {
        fetch.mockResolvedValue({
            ok: true,
            status: 200,
            statusText: 'OK',
            json: vi.fn(),
            text: vi.fn(async () => JSON.stringify({ deleted: true })),
        });

        await expect(client.delete('/connections/conn-1')).resolves.toEqual({ deleted: true });
    });

    it('surfaces JSON error bodies on failure', async () => {
        fetch.mockResolvedValue({
            ok: false,
            status: 403,
            statusText: '',
            json: vi.fn(async () => ({ error: 'Admin role required' })),
            text: vi.fn(async () => ''),
        });

        await expect(client.delete('/connections/conn-1')).rejects.toMatchObject({
            message: 'Admin role required',
            status: 403,
        });
    });
});
