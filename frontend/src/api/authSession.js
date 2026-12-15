import { client } from './client';

/**
 * Record a login or logout in the tenant audit trail.
 * Best-effort: failures are logged and never thrown so auth UX is not blocked.
 */
export async function reportAuthSession(action, details = undefined) {
    const body = { action };
    if (details !== undefined) {
        body.details = details;
    }
    try {
        await client.post('/auth/session', body);
    } catch (err) {
        console.warn(`Failed to audit ${action}`, err);
    }
}
