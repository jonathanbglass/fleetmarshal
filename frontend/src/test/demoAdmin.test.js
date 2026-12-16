import { describe, it, expect } from 'vitest';
import { canSetDemoFlag, parseDemoAdminEmails } from '../demoAdmin';

describe('demo admin allow list', () => {
    it('parses a comma-separated list and ignores blanks', () => {
        expect(parseDemoAdminEmails(' Demo-Admin@example.com, ,other@example.com ')).toEqual([
            'demo-admin@example.com',
            'other@example.com',
        ]);
        expect(parseDemoAdminEmails('')).toEqual([]);
    });

    it('allows only configured addresses', () => {
        const raw = 'demo-admin@example.com';
        expect(canSetDemoFlag('Demo-Admin@example.com', raw)).toBe(true);
        expect(canSetDemoFlag('support@example.com', raw)).toBe(false);
        expect(canSetDemoFlag('', raw)).toBe(false);
        expect(canSetDemoFlag('demo-admin@example.com', '')).toBe(false);
    });
});
