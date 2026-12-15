import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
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

function renderDetails() {
    return render(
        <MemoryRouter initialEntries={['/details/conn-1']}>
            <Routes>
                <Route path="/details/:id" element={<Details />} />
            </Routes>
        </MemoryRouter>
    );
}

function scanWithFinding() {
    return {
        score: 50,
        timestamp: 1700000000,
        organizationName: 'FleetMarshalDemo',
        details: [{
            id: 'account-1',
            name: 'Security Contact',
            category: 'Account',
            severity: 'High',
            status: 'Non-Compliant',
            findings: ['SECURITY alternate contact is missing'],
        }],
    };
}

describe('Details catalog fallback', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        client.get.mockImplementation(async (path) => {
            if (path === '/profile') return { role: 'Admin', email: 'admin@test.com', tier: 'pro' };
            if (path === '/scan/conn-1') return scanWithFinding();
            if (path === '/settings') return [];
            if (path.startsWith('/organization/')) return { organizationId: 'r-root', structure: [] };
            if (path.startsWith('/snapshots/')) return [];
            if (path === '/connections') return [{ id: 'conn-1', name: 'FleetMarshalDemo' }];
            if (path === '/inventory/conn-1') {
                const err = new Error('No original state inventory for this connection');
                err.status = 404;
                throw err;
            }
            return {};
        });
    });

    it('renders scan findings when GET /settings returns an empty catalog', async () => {
        renderDetails();
        expect(await screen.findByText('Security Contact')).toBeInTheDocument();
        expect(screen.getByText('1 of 1')).toBeInTheDocument();
        expect(screen.queryByText('0 of 0')).not.toBeInTheDocument();
    });

    it('renders scan findings when GET /settings fails after the scan loads', async () => {
        client.get.mockImplementation(async (path) => {
            if (path === '/profile') return { role: 'Admin', email: 'admin@test.com', tier: 'pro' };
            if (path === '/scan/conn-1') return scanWithFinding();
            if (path === '/settings') throw new Error('Not modified, but no cached copy is available.');
            if (path.startsWith('/organization/')) return { organizationId: 'r-root', structure: [] };
            if (path.startsWith('/snapshots/')) return [];
            if (path === '/connections') return [{ id: 'conn-1', name: 'FleetMarshalDemo' }];
            if (path === '/inventory/conn-1') {
                const err = new Error('No original state inventory for this connection');
                err.status = 404;
                throw err;
            }
            return {};
        });

        renderDetails();
        expect(await screen.findByText('Security Contact')).toBeInTheDocument();
        expect(screen.getByText('1 of 1')).toBeInTheDocument();
    });
});
