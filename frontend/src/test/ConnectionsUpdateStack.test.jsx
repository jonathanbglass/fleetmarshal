import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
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

describe('Connections Update stack', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        window.confirm = vi.fn(() => true);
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
        client.post.mockResolvedValue({
            updated: true,
            stackName: 'FleetMarshal-MgmtRole',
            message: 'Update started for FleetMarshal-MgmtRole.',
        });
    });

    it('calls update-stack and does not require disconnect', async () => {
        render(
            <MemoryRouter>
                <Connections />
            </MemoryRouter>,
        );

        fireEvent.click(await screen.findByRole('button', { name: /Actions for/i }));
        fireEvent.click(await screen.findByRole('menuitem', { name: 'Update stack' }));

        await waitFor(() => {
            expect(client.post).toHaveBeenCalledWith('/connections/conn-1/update-stack', {});
        });
        expect(client.delete).not.toHaveBeenCalled();
    });
});
