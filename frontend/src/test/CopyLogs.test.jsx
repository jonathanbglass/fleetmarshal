/**
 * Tests for the Copy Logs clipboard text builder.
 * 
 * This logic lives inline in Details.jsx's onClick handler.
 * We extract and test the text-building algorithm here to verify
 * that all data (logs + preview findings) is included.
 */
import { describe, it, expect } from 'vitest';

/**
 * Replicates the text-building logic from Details.jsx Copy Logs button.
 * If the implementation in Details.jsx changes, this function should be
 * updated to match (or ideally, the logic should be extracted to a shared util).
 */
function buildCopyText(remediationLog, previewData) {
    let text = '';
    if (remediationLog && remediationLog.length > 0) {
        text += remediationLog.map(e =>
            `[${new Date(e.timestamp * 1000).toLocaleTimeString()}] [${e.status}] ${e.message}`
        ).join('\n');
    }
    if (previewData && previewData.length > 0) {
        text += '\n\nFindings:\n';
        text += previewData.map(item => {
            let line = item.accountId ? `[${item.accountId}] ${item.accountName || ''} — ` : '';
            if (item.action) line += item.action;
            if (item.impact) line += item.impact;
            if (item.error) line += `ERROR: ${item.error}`;
            if (item.message) line += item.message;
            if (item.findings && item.findings.length > 0) {
                line += '\n  ' + item.findings.join('\n  ');
            }
            return line;
        }).join('\n');
    }
    return text;
}

describe('Copy Logs text builder', () => {
    it('includes execution log entries with timestamps', () => {
        const log = [
            { message: 'Starting scan...', status: 'INFO', timestamp: 1700000000 },
            { message: 'Scan complete.', status: 'SUCCESS', timestamp: 1700000005 },
        ];
        const text = buildCopyText(log, null);
        expect(text).toContain('[INFO] Starting scan...');
        expect(text).toContain('[SUCCESS] Scan complete.');
    });

    it('includes preview findings with account info', () => {
        const preview = [
            {
                accountId: '111222333444',
                accountName: 'Production',
                action: 'S3 access logging will be enabled',
                findings: ['CloudTrail bucket ct-logs does not have access logging enabled']
            }
        ];
        const text = buildCopyText([], preview);
        expect(text).toContain('Findings:');
        expect(text).toContain('[111222333444] Production');
        expect(text).toContain('S3 access logging will be enabled');
        expect(text).toContain('CloudTrail bucket ct-logs does not have access logging enabled');
    });

    it('includes multiple findings per account', () => {
        const preview = [
            {
                accountId: '111',
                accountName: 'Acct1',
                action: 'Will fix',
                findings: [
                    'Bucket A has no logging',
                    'Bucket B has no logging',
                    'Bucket C has no logging'
                ]
            }
        ];
        const text = buildCopyText([], preview);
        expect(text).toContain('Bucket A has no logging');
        expect(text).toContain('Bucket B has no logging');
        expect(text).toContain('Bucket C has no logging');
    });

    it('combines log entries and preview findings', () => {
        const log = [
            { message: 'Starting DRY-RUN preview...', status: 'INFO', timestamp: 1700000000 },
            { message: 'Preview: Found 2 accounts.', status: 'INFO', timestamp: 1700000001 },
        ];
        const preview = [
            {
                accountId: '111',
                accountName: 'Dev',
                action: 'Logging will be enabled',
                findings: ['Bucket X needs logging']
            },
            {
                accountId: '222',
                accountName: 'Prod',
                action: 'Logging will be enabled',
                findings: ['Bucket Y needs logging']
            }
        ];
        const text = buildCopyText(log, preview);

        // Should have both logs and findings
        expect(text).toContain('[INFO] Starting DRY-RUN preview...');
        expect(text).toContain('Findings:');
        expect(text).toContain('[111] Dev');
        expect(text).toContain('[222] Prod');
        expect(text).toContain('Bucket X needs logging');
        expect(text).toContain('Bucket Y needs logging');
    });

    it('handles preview items without findings array', () => {
        const preview = [
            {
                accountId: '999',
                accountName: 'Legacy',
                action: 'Will apply BPA',
                // No findings array
            }
        ];
        const text = buildCopyText([], preview);
        expect(text).toContain('[999] Legacy');
        expect(text).toContain('Will apply BPA');
        expect(text).not.toContain('undefined');
    });

    it('handles error items in preview', () => {
        const preview = [
            {
                accountId: '555',
                error: 'Access Denied'
            }
        ];
        const text = buildCopyText([], preview);
        expect(text).toContain('ERROR: Access Denied');
    });

    it('handles impact assessment items', () => {
        const preview = [
            {
                accountId: '777',
                accountName: 'Staging',
                impact: '3 public S3 buckets will be blocked'
            }
        ];
        const text = buildCopyText([], preview);
        expect(text).toContain('[777] Staging');
        expect(text).toContain('3 public S3 buckets will be blocked');
    });

    it('returns empty string when both inputs are null', () => {
        const text = buildCopyText(null, null);
        expect(text).toBe('');
    });

    it('returns empty string when both inputs are empty arrays', () => {
        const text = buildCopyText([], []);
        expect(text).toBe('');
    });
});
