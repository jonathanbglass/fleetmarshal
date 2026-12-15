import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api/client', () => ({
    client: {
        post: vi.fn(),
    },
}));

import { reportAuthSession } from '../api/authSession';
import { client } from '../api/client';

describe('reportAuthSession', () => {
    beforeEach(() => {
        client.post.mockResolvedValue({ message: 'ok' });
        vi.spyOn(console, 'warn').mockImplementation(() => {});
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('posts login to /auth/session', async () => {
        await reportAuthSession('login', { source: 'web' });
        expect(client.post).toHaveBeenCalledWith('/auth/session', {
            action: 'login',
            details: { source: 'web' },
        });
    });

    it('posts logout to /auth/session', async () => {
        await reportAuthSession('logout');
        expect(client.post).toHaveBeenCalledWith('/auth/session', {
            action: 'logout',
        });
    });

    it('swallows API errors so sign-out is not blocked', async () => {
        client.post.mockRejectedValue(new Error('network'));
        await expect(reportAuthSession('logout')).resolves.toBeUndefined();
        expect(console.warn).toHaveBeenCalled();
    });
});
