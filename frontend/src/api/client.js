import { fetchAuthSession } from 'aws-amplify/auth';
import config from '../config';
import { cachedGet, clearCache, invalidateAfterMutation, peek, HTTP_META } from './queryCache';

const getHeaders = async () => {
    const session = await fetchAuthSession();
    const token = session.tokens?.idToken?.toString();
    return {
        'Content-Type': 'application/json',
        'Authorization': token ? `Bearer ${token}` : '',
    };
};

function apiError(response, errorBody) {
    const errorMessage = (errorBody && errorBody.error)
        || `API Error: ${response.status}${response.statusText ? ` ${response.statusText}` : ''}`;
    const error = new Error(errorMessage);
    error.body = errorBody;
    error.status = response.status;
    return error;
}

async function parseErrorBody(response) {
    try {
        return await response.json();
    } catch {
        return null;
    }
}

function apiFetch(endpoint, init) {
    return fetch(`${config.API_BASE_URL}${endpoint}`, {
        cache: 'no-store',
        ...init,
    });
}

async function readJsonBody(response) {
    const text = await response.text();
    if (!text) return { empty: true, data: undefined };
    try {
        return { empty: false, data: JSON.parse(text) };
    } catch {
        throw new Error('Invalid JSON response from server.');
    }
}

/**
 * GET that participates in SWR. Never let the browser HTTP cache answer:
 * a stored 304 has an empty body, which used to wipe /settings and blank
 * the compliance table. If-None-Match is only the in-memory ETag.
 */
async function fetchGet(endpoint, ctx = {}) {
    const headers = await getHeaders();
    if (ctx.etag && !ctx.skipEtag) {
        headers['If-None-Match'] = ctx.etag;
    }
    const response = await apiFetch(endpoint, {
        method: 'GET',
        headers,
    });
    if (response.status === 304) {
        const prev = peek(endpoint);
        if (prev?.data !== undefined) {
            return { [HTTP_META]: true, data: prev.data, etag: response.headers.get('ETag') || ctx.etag };
        }
        if (!ctx.skipEtag) {
            return fetchGet(endpoint, { skipEtag: true });
        }
        throw apiError(response, { error: 'Not modified, but no cached copy is available.' });
    }
    if (!response.ok) {
        const errorBody = await parseErrorBody(response);
        throw apiError(response, errorBody);
    }
    const etag = response.headers.get('ETag') || undefined;
    const { empty, data } = await readJsonBody(response);
    if (empty) {
        const prev = peek(endpoint);
        if (prev?.data !== undefined) {
            return { [HTTP_META]: true, data: prev.data, etag: etag || ctx.etag };
        }
        if (!ctx.skipEtag) {
            return fetchGet(endpoint, { skipEtag: true });
        }
        throw new Error('Empty response from server.');
    }
    return { [HTTP_META]: true, data, etag };
}

export const client = {
    /**
     * GET with stale-while-revalidate for cacheable reads.
     * Pass `{ fresh: true }` to bypass (e.g. after a mutation when the
     * caller needs the new document immediately). Job/scan-status polls
     * are never cached.
     */
    get: async (endpoint, opts = {}) => cachedGet(endpoint, (ctx) => fetchGet(endpoint, ctx), opts),

    post: async (endpoint, body) => {
        const headers = await getHeaders();
        const response = await apiFetch(endpoint, {
            method: 'POST',
            headers,
            body: JSON.stringify(body),
        });
        if (!response.ok) {
            const errorBody = await parseErrorBody(response);
            throw apiError(response, errorBody);
        }
        const data = await response.json();
        invalidateAfterMutation('POST', endpoint);
        return data;
    },

    put: async (endpoint, body) => {
        const headers = await getHeaders();
        const response = await apiFetch(endpoint, {
            method: 'PUT',
            headers,
            body: JSON.stringify(body),
        });
        if (!response.ok) {
            const errorBody = await parseErrorBody(response);
            const errorMessage = (errorBody && errorBody.error) || `API Error: ${response.statusText}`;
            const error = new Error(errorMessage);
            error.body = errorBody;
            error.status = response.status;
            throw error;
        }
        const data = await response.json();
        invalidateAfterMutation('PUT', endpoint);
        return data;
    },

    delete: async (endpoint) => {
        const headers = await getHeaders();
        const response = await apiFetch(endpoint, {
            method: 'DELETE',
            headers,
        });
        if (!response.ok) {
            const errorBody = await parseErrorBody(response);
            throw apiError(response, errorBody);
        }
        invalidateAfterMutation('DELETE', endpoint.split('?')[0]);
        if (response.status === 204 || response.status === 205) {
            return null;
        }
        const text = await response.text();
        if (!text) return null;
        return JSON.parse(text);
    },

    clearCache,
};
