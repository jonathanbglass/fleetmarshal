import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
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
    const ProfileContext = React.createContext({ tier: 'paid', role: 'Admin', email: 'admin@test.com' });
    return { ProfileContext };
});

import { client } from '../api/client';

describe('Details original-state inventory', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        window.confirm = vi.fn(() => true);
        client.get.mockImplementation(async (path) => {
            if (path === '/profile') return { role: 'Admin', email: 'admin@test.com' };
            if (path === `/scan/conn-1`) {
                return {
                    score: 80,
                    timestamp: 1700000000,
                    organizationName: 'Test Org',
                    details: [],
                };
            }
            if (path === '/settings') return [];
            if (path.startsWith('/organization/')) {
                return {
                    organizationId: 'r-root',
                    structure: [{ id: 'r-root', name: 'Root', type: 'ROOT', children: [] }],
                };
            }
            if (path.startsWith('/snapshots/')) return [];
            if (path === '/connections') {
                return [{ id: 'conn-1', name: 'Test Org', orgId: 'o-1' }];
            }
            if (path === '/inventory/conn-1') {
                const err = new Error('No original state inventory for this connection');
                err.status = 404;
                throw err;
            }
            return {};
        });
        client.post.mockResolvedValue({
            alreadyCaptured: false,
            capturedAt: 1700000100,
            sk: 'ORIGINAL#1700000100',
            summary: { accountCount: 1, policyCount: 0, attachmentCount: 0, controlCount: 0 },
            message: 'Original state inventory captured.',
        });
    });

    it('lets Admin capture original state from Organization tab', async () => {
        render(
            <MemoryRouter initialEntries={['/details/conn-1']}>
                <Routes>
                    <Route path="/details/:id" element={<Details />} />
                </Routes>
            </MemoryRouter>,
        );

        const orgTab = await screen.findByRole('button', { name: /Organization Structure/i });
        fireEvent.click(orgTab);

        const captureBtn = await screen.findByRole('button', { name: 'Capture original state' });
        fireEvent.click(captureBtn);

        await waitFor(() => {
            expect(client.post).toHaveBeenCalledWith('/inventory/conn-1/capture', { rebaseline: false });
        });
    });
});
