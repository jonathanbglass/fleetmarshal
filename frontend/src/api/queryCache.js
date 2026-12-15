/**
 * In-memory stale-while-revalidate cache for authenticated GET responses.
 *
 * Keys are `${tenantId}:${endpoint}` so two tenants in the same browser
 * (logout/login) never share entries. Job polls and forced refreshes skip
 * the cache. Mutations must call invalidate() (client.js does this).
 */

export const STALE_MS = 15_000;
export const MAX_AGE_MS = 5 * 60_000;
/** Marker so cachedGet can store ETags without colliding with API payloads. */
export const HTTP_META = '__fmHttp';

const store = new Map();
let tenantId = '';

export function getTenantId() {
    return tenantId;
}

export function setTenantId(id) {
    const next = id || '';
    if (next === tenantId) return;
    if (next && tenantId !== next) {
        for (const [key, entry] of [...store.entries()]) {
            if (key.startsWith('_anon:')) {
                store.set(`${next}:${key.slice('_anon:'.length)}`, entry);
                store.delete(key);
            }
        }
    }
    tenantId = next;
}

export function clearCache() {
    store.clear();
    tenantId = '';
}

export function cacheKey(endpoint) {
    return `${tenantId || '_anon'}:${endpoint}`;
}

export function isCacheableGet(endpoint) {
    if (!endpoint || typeof endpoint !== 'string') return false;
    if (endpoint.startsWith('/jobs/')) return false;
    if (endpoint.startsWith('/scan-status/')) return false;
    if (endpoint.startsWith('/impact/')) return false;
    if (endpoint.startsWith('/policy/status')) return false;
    if (endpoint.startsWith('/policy/history')) return false;
    if (endpoint.includes('refresh=true')) return false;
    if (endpoint.startsWith('/auth/')) return false;
    return true;
}

function prefixesForMutation(method, endpoint) {
    const m = (method || '').toUpperCase();
    if (m === 'GET') return [];
    const prefixes = [];
    if (endpoint.startsWith('/scan')) {
        prefixes.push('/connections', '/scan/', '/scan-history/', '/snapshots/', '/assets/', '/organization/');
    }
    if (endpoint.startsWith('/connections')) {
        prefixes.push('/connections');
    }
    if (endpoint.startsWith('/remediate') || endpoint.startsWith('/revert')) {
        prefixes.push('/connections', '/scan/', '/scan-history/', '/snapshots/', '/assets/');
    }
    if (endpoint.startsWith('/inventory')) {
        prefixes.push('/inventory/');
    }
    if (endpoint === '/profile' || endpoint === '/tenant' || endpoint.startsWith('/tenant')) {
        prefixes.push('/profile');
    }
    if (endpoint.startsWith('/policy/')) {
        prefixes.push('/policy/');
    }
    if (endpoint.startsWith('/settings')) {
        prefixes.push('/settings');
    }
    if (endpoint.startsWith('/terraform-repos')) {
        prefixes.push('/terraform-repos');
    }
    return prefixes;
}

export function invalidate(matchers) {
    const list = Array.isArray(matchers) ? matchers : [matchers];
    for (const key of [...store.keys()]) {
        const endpoint = key.slice(key.indexOf(':') + 1);
        if (list.some((m) => !m || endpoint === m || endpoint.startsWith(m))) {
            store.delete(key);
        }
    }
}

export function invalidateAfterMutation(method, endpoint) {
    const prefixes = prefixesForMutation(method, endpoint);
    if (prefixes.length) invalidate(prefixes);
}

export function peek(endpoint) {
    return store.get(cacheKey(endpoint));
}

function unwrap(raw) {
    if (raw && typeof raw === 'object' && raw[HTTP_META]) {
        return { data: raw.data, etag: raw.etag };
    }
    return { data: raw, etag: undefined };
}

/**
 * Read-through SWR cache.
 * @param {string} endpoint
 * @param {() => Promise<any>} fetcher
 * @param {{ fresh?: boolean }} [opts]
 */
export async function cachedGet(endpoint, fetcher, opts = {}) {
    if (opts.fresh || !isCacheableGet(endpoint)) {
        const { data, etag } = unwrap(await fetcher({ etag: peek(endpoint)?.etag }));
        rememberProfileTenant(endpoint, data);
        if (isCacheableGet(endpoint)) {
            store.set(cacheKey(endpoint), { data, etag, at: Date.now(), inflight: null });
        }
        return data;
    }

    const key = cacheKey(endpoint);
    const entry = store.get(key);
    const now = Date.now();

    if (entry?.data !== undefined && now - entry.at < MAX_AGE_MS) {
        if (now - entry.at >= STALE_MS && !entry.inflight) {
            const inflight = fetcher({ etag: entry.etag })
                .then((raw) => {
                    const { data, etag } = unwrap(raw);
                    rememberProfileTenant(endpoint, data);
                    store.set(cacheKey(endpoint), { data, etag, at: Date.now(), inflight: null });
                    return data;
                })
                .catch(() => {
                    const cur = store.get(key);
                    if (cur) store.set(key, { ...cur, inflight: null });
                    return entry.data;
                });
            store.set(key, { ...entry, inflight });
        }
        return entry.data;
    }

    if (entry?.inflight) return entry.inflight;

    const inflight = fetcher({ etag: entry?.etag })
        .then((raw) => {
            const { data, etag } = unwrap(raw);
            rememberProfileTenant(endpoint, data);
            store.set(cacheKey(endpoint), { data, etag, at: Date.now(), inflight: null });
            return data;
        })
        .catch((err) => {
            store.delete(key);
            throw err;
        });
    store.set(key, { data: entry?.data, etag: entry?.etag, at: entry?.at || 0, inflight });
    return inflight;
}

function rememberProfileTenant(endpoint, data) {
    if (endpoint === '/profile' && data && typeof data === 'object' && data.tenantId) {
        setTenantId(data.tenantId);
    }
}
