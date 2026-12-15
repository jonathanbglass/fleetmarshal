import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import PipelineStatus from '../components/PipelineStatus';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
    },
}));

import { client } from '../api/client';

describe('PipelineStatus', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it('shows the latest commit message even when status GET fails', async () => {
        client.get.mockImplementation(async (path) => {
            if (path.startsWith('/policy/status/')) {
                throw new Error('Decimal serialize');
            }
            if (path.startsWith('/policy/history/')) {
                return {
                    commits: [{
                        sha: '261969a',
                        message: 'Update policies for FleetMarshalDemo (o-exampleorg1): Enable EBS Encryption by Default (storage-3)',
                        date: '2026-08-22T21:20:14Z',
                    }],
                };
            }
            return {};
        });

        render(<PipelineStatus orgId="o-exampleorg1" autoRefresh={false} />);

        await waitFor(() => {
            expect(screen.getByText('Deployment Pipeline')).toBeInTheDocument();
        });
        expect(screen.getByText(/EBS Encryption by Default/)).toBeInTheDocument();
        expect(screen.queryByText('No Deployments Yet')).toBeNull();
        expect(screen.getAllByText('Applied').length).toBeGreaterThan(0);
    });

    it('refetches history when refreshKey changes', async () => {
        client.get.mockImplementation(async (path) => {
            if (path.startsWith('/policy/status/')) return { status: 'applied' };
            if (path.startsWith('/policy/history/')) {
                return { commits: [{ sha: 'aaa1111', message: 'Enable S3 Bucket Encryption (storage-2)' }] };
            }
            return {};
        });

        const { rerender } = render(
            <PipelineStatus orgId="o-1" autoRefresh={false} refreshKey={0} />
        );
        await waitFor(() => {
            expect(screen.getByText(/S3 Bucket Encryption/)).toBeInTheDocument();
        });

        client.get.mockImplementation(async (path) => {
            if (path.startsWith('/policy/status/')) return { status: 'applied' };
            if (path.startsWith('/policy/history/')) {
                return { commits: [{ sha: '261969a', message: 'Enable EBS Encryption by Default (storage-3)' }] };
            }
            return {};
        });

        rerender(<PipelineStatus orgId="o-1" autoRefresh={false} refreshKey={1} />);
        await waitFor(() => {
            expect(screen.getByText(/EBS Encryption by Default/)).toBeInTheDocument();
        });
    });
});
