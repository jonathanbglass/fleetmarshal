import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import OrgTree from '../components/OrgTree';
import Migrate from '../pages/Migrate';
import { client } from '../api/client';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
    },
}));

const tree = [
    {
        id: 'r-1', name: 'Root', type: 'ROOT', children: [
            { id: '111111111111', name: 'App Prod', type: 'ACCOUNT', reachable: true },
            { id: '999999999999', name: 'Mgmt', type: 'ACCOUNT', reachable: true },
        ],
    },
];

describe('OrgTree', () => {
    it('renders OU and account badges', () => {
        render(
            <OrgTree nodes={[{ id: 'ou-1', name: 'Workloads', type: 'OU', children: tree[0].children }]} />
        );
        expect(screen.getByText('Workloads')).toBeInTheDocument();
        expect(screen.getByText('App Prod')).toBeInTheDocument();
        expect(screen.getAllByText('Reachable').length).toBeGreaterThan(0);
    });
});

describe('Migrate wizard', () => {
    afterEach(() => {
        vi.clearAllMocks();
    });

    it('creates a plan, shows leave-deny findings, and blocks continue', async () => {
        const user = userEvent.setup();
        client.get.mockImplementation((endpoint) => {
            if (endpoint === '/connections') {
                return Promise.resolve([
                    { id: 'm1', name: 'Master Org', orgRole: 'master' },
                    { id: 's1', name: 'Source Org', orgRole: 'source' },
                ]);
            }
            if (String(endpoint).includes('include=snapshots')) {
                return Promise.resolve({
                    planId: 'p1',
                    sourceSnapshot: { managementAccountId: '999999999999', structure: tree },
                    masterSnapshot: { structure: tree },
                });
            }
            return Promise.resolve({});
        });
        client.post.mockResolvedValue({
            planId: 'p1',
            status: 'blocked',
            findingsSummary: { blocker: 1, high: 0, medium: 0 },
            findings: [{
                code: 'LEAVE_DENIED',
                severity: 'blocker',
                accountName: 'App Prod',
                title: 'SCP denies organizations:LeaveOrganization',
                detail: 'Policy DenyLeave blocks leaving.',
            }],
        });

        await act(async () => {
            render(
                <MemoryRouter>
                    <Migrate />
                </MemoryRouter>
            );
        });

        await waitFor(() => {
            expect(screen.getByText('Migrate / Import')).toBeInTheDocument();
        });

        await user.selectOptions(screen.getByLabelText(/Master organization/i), 'm1');
        await user.selectOptions(screen.getByLabelText(/Source organization/i), 's1');
        await user.click(screen.getByRole('button', { name: 'Continue' }));
        await user.click(screen.getByRole('button', { name: /Run discover/i }));

        await waitFor(() => {
            expect(screen.getByText('LEAVE_DENIED')).toBeInTheDocument();
        });
        expect(screen.getByText(/1 blockers/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Continue to scope/i })).toBeDisabled();
        expect(client.post).toHaveBeenCalledWith('/adoption/plans', expect.objectContaining({
            masterConnectionId: 'm1',
            sourceConnectionId: 's1',
        }));
    });
});
