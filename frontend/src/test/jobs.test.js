import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
    },
}));

import { client } from '../api/client';
import { isAsyncJob, unwrapJob, waitForJob } from '../api/jobs';

describe('jobs helpers', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        client.get.mockReset();
        client.post.mockReset();
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('detects 202 running jobs', () => {
        expect(isAsyncJob({ jobId: 'j1', status: 'running' })).toBe(true);
        expect(isAsyncJob({ executionLog: [] })).toBe(false);
        expect(isAsyncJob({ jobId: 'j1', status: 'complete' })).toBe(false);
    });

    it('returns sync payloads unchanged', async () => {
        const sync = { executionLog: [{ message: 'done' }], reverted: true };
        await expect(unwrapJob(sync)).resolves.toEqual(sync);
    });

    it('polls until complete and flattens result', async () => {
        client.get
            .mockResolvedValueOnce({ jobId: 'j1', status: 'running' })
            .mockResolvedValueOnce({
                jobId: 'j1',
                status: 'complete',
                executionLog: [{ message: 'ok' }],
                result: { reverted: true, revertedCount: 2 },
            });

        const pending = unwrapJob({ jobId: 'j1', status: 'running' });
        await vi.runAllTimersAsync();
        const result = await pending;

        expect(result.reverted).toBe(true);
        expect(result.revertedCount).toBe(2);
        expect(result.executionLog[0].message).toBe('ok');
        expect(client.get).toHaveBeenCalledWith('/jobs/j1');
    });

    it('throws when the job errors', async () => {
        client.get.mockResolvedValue({ jobId: 'j1', status: 'error', error: 'boom' });
        const pending = waitForJob('j1', { intervalMs: 10, maxAttempts: 3 });
        const assertion = expect(pending).rejects.toThrow('boom');
        await vi.runAllTimersAsync();
        await assertion;
    });
});
