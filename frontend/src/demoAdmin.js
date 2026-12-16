/** Who may mark a connection as a demo. Empty means nobody. */

export function parseDemoAdminEmails(raw) {
    return String(raw || '')
        .split(',')
        .map((email) => email.trim().toLowerCase())
        .filter(Boolean);
}

export function canSetDemoFlag(email, raw = import.meta.env.VITE_DEMO_ADMIN_EMAILS) {
    const normalized = String(email || '').trim().toLowerCase();
    if (!normalized) return false;
    return parseDemoAdminEmails(raw).includes(normalized);
}
