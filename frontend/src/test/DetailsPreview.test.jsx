import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import Details from '../pages/Details';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
    },
}));

vi.mock('../api/jobs', () => ({
    unwrapJob: vi.fn(async (r) => r),
    waitForScan: vi.fn(),
}));

vi.mock('../components/Toast', () => ({
    useToast: () => ({
        addToast: vi.fn(),
        ToastContainer: () => null,
    }),
}));

vi.mock('../App', () => {
    const React = require('react');
    const ProfileContext = React.createContext({
        tier: 'pro',
        role: 'Admin',
        email: 'admin@test.com',
    });
    return { ProfileContext };
});

import { client } from '../api/client';
import { unwrapJob } from '../api/jobs';

function renderDetails() {
    return render(
        <MemoryRouter initialEntries={['/details/conn-1']}>
            <Routes>
                <Route path="/details/:id" element={<Details />} />
            </Routes>
        </MemoryRouter>
    );
}

describe('Details Preview modal', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        client.get.mockImplementation(async (path) => {
            if (path === '/profile') return { role: 'Admin', email: 'admin@test.com', tier: 'pro' };
            if (path === '/scan/conn-1') {
                return {
                    score: 50,
                    timestamp: 1700000000,
                    organizationName: 'Test Org',
                    details: [{
                        id: 'iam-3',
                        status: 'Non-Compliant',
                        findings: ['alice has console access but no MFA device'],
                    }],
                };
            }
            if (path === '/settings') {
                return [{
                    id: 'iam-3',
                    name: 'MFA for IAM Users',
                    category: 'IAM',
                    severity: 'High',
                    description: 'MFA should be enabled for all IAM users with console access.',
                }];
            }
            if (path.startsWith('/organization/')) {
                return { organizationId: 'r-root', structure: [] };
            }
            if (path.startsWith('/snapshots/')) return [];
            if (path === '/connections') return [{ id: 'conn-1', name: 'Test Org' }];
            if (path === '/inventory/conn-1') {
                const err = new Error('No original state inventory for this connection');
                err.status = 404;
                throw err;
            }
            return {};
        });
    });

    it('shows Preparing Preview instead of Remediating while a dry-run is in flight', async () => {
        let resolvePreview;
        unwrapJob.mockImplementation(() => new Promise((resolve) => {
            resolvePreview = resolve;
        }));
        client.post.mockResolvedValue({ jobId: 'j1', status: 'running' });

        renderDetails();
        const previewBtn = await screen.findByRole('button', { name: 'Preview' });
        await act(async () => {
            fireEvent.click(previewBtn);
        });

        expect(await screen.findByText('Preparing Preview')).toBeInTheDocument();
        expect(screen.queryByText('Remediating...')).not.toBeInTheDocument();

        await act(async () => {
            resolvePreview({
                preview: [{
                    action: 'FleetMarshal cannot enroll MFA devices for IAM users.',
                    findings: ['alice has console access but no MFA device'],
                }],
                executionLog: [{ message: 'DRY-RUN', status: 'INFO', timestamp: 1700000000 }],
            });
        });

        await waitFor(() => {
            expect(screen.getByText('Preview / Impact Assessment')).toBeInTheDocument();
        });
        expect(screen.getByText(/cannot enroll MFA/i)).toBeInTheDocument();
    });

    it('hides Fix Issue for scan-only controls and keeps it for Lambda remediations', async () => {
        client.get.mockImplementation(async (path) => {
            if (path === '/profile') return { role: 'Admin', email: 'admin@test.com', tier: 'pro' };
            if (path === '/scan/conn-1') {
                return {
                    score: 40,
                    timestamp: 1700000000,
                    organizationName: 'Test Org',
                    details: [
                        {
                            id: 'iam-3',
                            status: 'Non-Compliant',
                            findings: ['alice has console access but no MFA device'],
                        },
                        {
                            id: 'storage-1',
                            status: 'Non-Compliant',
                            findings: ['bucket-a is public'],
                        },
                    ],
                };
            }
            if (path === '/settings') {
                return [
                    { id: 'iam-3', name: 'MFA for IAM Users', category: 'IAM', severity: 'High', description: 'MFA' },
                    { id: 'storage-1', name: 'Block Public Access for S3 Buckets', category: 'Storage', severity: 'High', description: 'BPA' },
                ];
            }
            if (path.startsWith('/organization/')) return { organizationId: 'r-root', structure: [] };
            if (path.startsWith('/snapshots/')) return [];
            if (path === '/connections') return [{ id: 'conn-1', name: 'Test Org' }];
            if (path === '/inventory/conn-1') {
                const err = new Error('No original state inventory for this connection');
                err.status = 404;
                throw err;
            }
            return {};
        });

        renderDetails();
        expect(await screen.findByText('MFA for IAM Users')).toBeInTheDocument();
        expect(screen.getByText('Block Public Access for S3 Buckets')).toBeInTheDocument();
        const fixButtons = screen.getAllByRole('button', { name: 'Fix Issue' });
        expect(fixButtons).toHaveLength(1);
    });
});
