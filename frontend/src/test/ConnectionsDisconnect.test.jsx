import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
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

describe('Connections disconnect scope', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        client.get.mockImplementation(async (path) => {
            if (path === '/profile') return { role: 'Admin', email: 'admin@test.com' };
            if (path === '/connections') {
                return [{
                    id: 'conn-1',
                    name: 'Example Organization MBA',
                    roleArn: 'arn:aws:iam::123:role/FleetMarshalRole',
                    orgRole: 'master',
                }];
            }
            return {};
        });
    });

    it('shows destructive baseline warning when that scope is selected', async () => {
        render(
            <MemoryRouter>
                <Connections />
            </MemoryRouter>,
        );

        // Disconnect lives in the row ⋯ menu
        fireEvent.click(await screen.findByRole('button', { name: /Actions for/i }));
        fireEvent.click(await screen.findByRole('menuitem', { name: 'Disconnect' }));

        expect(await screen.findByText(/Disconnect “Example Organization MBA”/)).toBeInTheDocument();
        expect(screen.getByText(/Security baseline StackSet/i)).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();

        fireEvent.click(screen.getByText(/Security baseline StackSet/i));

        const warning = await screen.findByRole('alert');
        expect(warning).toHaveTextContent(/Destructive: removing the security baseline/i);
        expect(warning).toHaveTextContent(/Restore FleetMarshal remediations/i);
    });

    it('sends restoreRemediations query flag when selected', async () => {
        client.delete.mockResolvedValue({
            deleted: true,
            restore: { revertedCount: 2 },
        });
        render(
            <MemoryRouter>
                <Connections />
            </MemoryRouter>,
        );

        fireEvent.click(await screen.findByRole('button', { name: /Actions for/i }));
        fireEvent.click(await screen.findByRole('menuitem', { name: 'Disconnect' }));
        fireEvent.click(screen.getByText(/Restore FleetMarshal remediations/i));
        const dialog = screen.getByRole('alertdialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Disconnect' }));

        await waitFor(() => {
            expect(client.delete).toHaveBeenCalled();
        });
        const called = client.delete.mock.calls[0][0];
        expect(called).toContain('restoreRemediations=true');
    });
});
