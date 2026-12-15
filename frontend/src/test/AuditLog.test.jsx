import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
    },
}));

import AuditLog from '../pages/AuditLog';
import { client } from '../api/client';

const ENTRIES = [
    {
        timestamp: '2026-08-18T10:00:00.000Z#a',
        createdAt: '2026-08-18T10:00:00.000Z',
        userEmail: 'admin@test.com',
        action: 'scan_completed',
        category: 'scan',
        details: '{"score":90}',
        result: 'success',
    },
    {
        timestamp: '2026-08-18T11:00:00.000Z#b',
        createdAt: '2026-08-18T11:00:00.000Z',
        userEmail: 'admin@test.com',
        action: 'remediate_storage-1',
        category: 'remediation',
        details: '{"summary":"Fixed 1 account"}',
        result: 'success',
    },
    {
        timestamp: '2026-08-18T12:00:00.000Z#c',
        createdAt: '2026-08-18T12:00:00.000Z',
        userEmail: 'admin@test.com',
        action: 'adoption_plan_created',
        category: 'adoption',
        details: 'plan p-1',
        result: 'success',
    },
];

async function renderAuditLog() {
    let result;
    await act(async () => {
        result = render(
            <MemoryRouter>
                <AuditLog />
            </MemoryRouter>
        );
    });
    return result;
}

describe('AuditLog', () => {
    beforeEach(() => {
        client.get.mockResolvedValue(ENTRIES);
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('includes scan, remediation, adoption, saml, and auth in the category filter', async () => {
        await renderAuditLog();
        await waitFor(() => expect(client.get).toHaveBeenCalledWith('/audit'));

        const select = screen.getByRole('combobox');
        const values = [...select.querySelectorAll('option')].map(o => o.value);
        expect(values).toEqual([
            'all', 'invitation', 'tenant', 'member', 'connection',
            'scan', 'remediation', 'adoption', 'saml', 'auth',
        ]);
    });

    it('filters entries by the selected category', async () => {
        await renderAuditLog();
        await waitFor(() => screen.getByText('scan_completed'));

        fireEvent.change(screen.getByRole('combobox'), { target: { value: 'adoption' } });

        expect(screen.getByText('adoption_plan_created')).toBeTruthy();
        expect(screen.queryByText('scan_completed')).toBeNull();
        expect(screen.queryByText('remediate_storage-1')).toBeNull();
    });
});
