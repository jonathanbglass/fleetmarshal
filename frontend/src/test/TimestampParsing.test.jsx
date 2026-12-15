import { describe, it, expect } from 'vitest';

/**
 * Tests for the timestamp parsing logic used in the Details audit log.
 *
 * DynamoDB stores `timestamp` as `ISO_STRING#uuid` (sort key).
 * Newer entries also have `createdAt` (clean ISO string).
 * The frontend must correctly parse both formats.
 */

// This is the exact logic from Details.jsx lines 539-543
function parseAuditTimestamp(entry) {
    const raw = entry.createdAt || entry.timestamp || '';
    const clean = raw.includes('#') ? raw.split('#')[0] : raw;
    const d = new Date(clean);
    return isNaN(d.getTime()) ? raw : d.toLocaleString();
}

describe('Audit Log Timestamp Parsing', () => {
    it('parses a clean ISO createdAt timestamp', () => {
        const entry = {
            createdAt: '2025-12-14T10:30:00.000Z',
            timestamp: '2025-12-14T10:30:00.000Z#abc-def-123',
        };
        const result = parseAuditTimestamp(entry);
        expect(result).not.toBe('');
        expect(result).not.toContain('#');
        // Should be a valid localized date string
        const parsed = new Date('2025-12-14T10:30:00.000Z');
        expect(result).toBe(parsed.toLocaleString());
    });

    it('strips UUID suffix from timestamp when createdAt is missing', () => {
        const entry = {
            timestamp: '2025-12-14T10:30:00.000Z#abc-def-123',
        };
        const result = parseAuditTimestamp(entry);
        expect(result).not.toContain('#');
        const parsed = new Date('2025-12-14T10:30:00.000Z');
        expect(result).toBe(parsed.toLocaleString());
    });

    it('handles timestamp without UUID suffix', () => {
        const entry = {
            timestamp: '2025-12-14T10:30:00.000Z',
        };
        const result = parseAuditTimestamp(entry);
        const parsed = new Date('2025-12-14T10:30:00.000Z');
        expect(result).toBe(parsed.toLocaleString());
    });

    it('prefers createdAt over timestamp when both exist', () => {
        const entry = {
            createdAt: '2025-12-15T00:00:00.000Z',
            timestamp: '2025-12-14T00:00:00.000Z#xyz',
        };
        const result = parseAuditTimestamp(entry);
        const expected = new Date('2025-12-15T00:00:00.000Z');
        expect(result).toBe(expected.toLocaleString());
    });

    it('returns raw string for completely unparseable timestamps', () => {
        const entry = {
            timestamp: 'not-a-date',
        };
        const result = parseAuditTimestamp(entry);
        expect(result).toBe('not-a-date');
    });

    it('handles empty entry gracefully', () => {
        const entry = {};
        const result = parseAuditTimestamp(entry);
        expect(result).toBe('');
    });

    it('handles UUID-only timestamp', () => {
        const entry = {
            timestamp: '#abc-def-123',
        };
        const result = parseAuditTimestamp(entry);
        // split('#')[0] yields '', which is not a valid date → fallback to raw
        expect(result).toBe('#abc-def-123');
    });

    it('handles timestamps with timezone offset', () => {
        const entry = {
            timestamp: '2025-12-14T10:30:00+05:00#uuid-here',
        };
        const result = parseAuditTimestamp(entry);
        expect(result).not.toContain('#');
        const parsed = new Date('2025-12-14T10:30:00+05:00');
        expect(result).toBe(parsed.toLocaleString());
    });

    it('handles createdAt that is null with valid timestamp', () => {
        const entry = {
            createdAt: null,
            timestamp: '2025-12-14T10:30:00.000Z#id',
        };
        const result = parseAuditTimestamp(entry);
        const parsed = new Date('2025-12-14T10:30:00.000Z');
        expect(result).toBe(parsed.toLocaleString());
    });
});
