import { client } from './client';

export function isAsyncJob(response) {
    return Boolean(response && response.jobId && response.status === 'running');
}

/**
 * Poll GET /jobs/{jobId} until complete or error.
 * @param {string} jobId
 * @param {{ intervalMs?: number, maxAttempts?: number, onUpdate?: function }} [opts]
 */
export async function waitForJob(jobId, { intervalMs = 2000, maxAttempts = 150, onUpdate } = {}) {
    let last = null;
    for (let i = 0; i < maxAttempts; i++) {
        last = await client.get(`/jobs/${jobId}`);
        if (onUpdate) onUpdate(last);
        if (last.status === 'complete') return last;
        if (last.status === 'error') {
            const err = new Error(last.error || 'Job failed');
            err.body = last.result || last;
            err.status = 500;
            throw err;
        }
        await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }
    const err = new Error('Timed out waiting for job to complete');
    err.body = last;
    throw err;
}

/**
 * If the API returned 202 { jobId, status: 'running' }, poll until the job
 * finishes and flatten `result` so callers can keep using executionLog etc.
 */
export async function unwrapJob(response, opts) {
    if (!isAsyncJob(response)) return response;
    const job = await waitForJob(response.jobId, opts);
    const result = job.result && typeof job.result === 'object' ? job.result : {};
    return {
        ...result,
        executionLog: job.executionLog || result.executionLog,
        jobId: job.jobId,
        jobStatus: job.status,
    };
}

/** Poll GET /scan-status/{connectionId} after kicking off a scan. */
export async function waitForScan(connectionId, { intervalMs = 3000, maxAttempts = 60 } = {}) {
    for (let i = 0; i < maxAttempts; i++) {
        await new Promise((resolve) => setTimeout(resolve, intervalMs));
        try {
            const status = await client.get(`/scan-status/${connectionId}`);
            if (status.scanStatus === 'complete' || status.scanStatus === 'error') {
                return status;
            }
        } catch {
            // Network blip — keep polling
        }
    }
    return { scanStatus: 'timeout' };
}
