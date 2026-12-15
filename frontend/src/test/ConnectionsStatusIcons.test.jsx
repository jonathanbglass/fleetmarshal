import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Connections from '../pages/Connections';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
    },
}));

vi.mock('../components/Toast', () => ({
    useToast: () => ({
        addToast: vi.fn(),
        ToastContainer: () => null,
    }),
}));

import { client } from '../api/client';

describe('Connections list presentation', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        client.get.mockImplementation(async (path) => {
            if (path === '/profile') return { role: 'Admin', email: 'admin@test.com' };
            if (path === '/connections') {
                return [
                    {
                        id: 'conn-ok',
                        name: 'Healthy Org',
                        roleArn: 'arn:aws:iam::111111111111:role/FleetMarshalRole',
                        orgId: 'o-abc123',
                        orgRole: 'master',
                        status: 'Connected',
                        isControlTower: true,
                    },
                    {
                        id: 'conn-err',
                        name: 'Broken Org',
                        roleArn: 'arn:aws:iam::222222222222:role/FleetMarshalRole',
                        orgId: 'o-def456',
                        orgRole: 'standalone',
                        status: 'Error',
                        isDemo: true,
                    },
                    {
                        id: 'conn-pending',
                        name: 'Pending Org',
                        roleArn: 'arn:aws:iam::333333333333:role/FleetMarshalRole',
                        orgId: 'o-ghi789',
                        orgRole: 'source',
                        status: 'Connecting',
                    },
                ];
            }
            return {};
        });
    });

    it('renders card rows with status icons and shortened role ARN', async () => {
        render(
            <MemoryRouter>
                <Connections />
            </MemoryRouter>,
        );

        expect(await screen.findByLabelText('Connected organizations')).toBeInTheDocument();
        expect(screen.getByLabelText('Connected')).toBeInTheDocument();
        expect(screen.getByLabelText('Error')).toBeInTheDocument();
        expect(screen.getByLabelText('Connecting')).toBeInTheDocument();
        expect(screen.getByLabelText('Demo connection')).toBeInTheDocument();

        expect(screen.queryByText('Connected')).not.toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();

        expect(screen.getByText('Healthy Org')).toBeInTheDocument();
        expect(screen.getByText('Control Tower')).toBeInTheDocument();
        expect(screen.getByText('o-abc123')).toBeInTheDocument();

        // ARN is shortened; full value is on the copy control
        const copyArn = screen.getByRole('button', {
            name: /Copy role ARN arn:aws:iam::111111111111:role\/FleetMarshalRole/,
        });
        expect(copyArn).toHaveTextContent('role/FleetMarshalRole');
    });

    it('puts admin actions in a single row menu', async () => {
        render(
            <MemoryRouter>
                <Connections />
            </MemoryRouter>,
        );

        fireEvent.click(await screen.findByRole('button', { name: /Actions for Healthy Org/i }));

        expect(screen.getByRole('menuitem', { name: 'Edit' })).toHaveAttribute(
            'title',
            'Rename this connection or change its assume-role ARN',
        );
        expect(screen.getByRole('menuitem', { name: 'Update stack' })).toHaveAttribute(
            'title',
            expect.stringMatching(/latest template/i),
        );
        expect(screen.getByRole('menuitem', { name: 'Disconnect' })).toHaveAttribute(
            'title',
            expect.stringMatching(/clean up AWS/i),
        );
        // Already master — Set Master should not appear
        expect(screen.queryByRole('menuitem', { name: 'Set Master' })).not.toBeInTheDocument();
    });
});
