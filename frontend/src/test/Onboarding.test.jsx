import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Onboarding from '../pages/Onboarding';

vi.mock('../api/client', () => ({
    client: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}));
vi.mock('../api/jobs', () => ({
    waitForScan: vi.fn(),
}));
vi.mock('../App', () => {
    const React = require('react');
    const ProfileContext = React.createContext({
        role: 'Admin',
        email: 'admin@test.com',
        tenantId: 't-1',
        businessName: 'My Organization',
    });
    return { ProfileContext };
});

import { client } from '../api/client';

describe('Onboarding wizard', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        client.get.mockImplementation(async (path) => {
            if (path === '/connections') return [];
            return {};
        });
        client.put.mockResolvedValue({ message: 'ok' });
        client.post.mockResolvedValue({ id: 'conn-1' });
    });

    it('requires a 12-digit MBA account id on step 1', async () => {
        render(
            <MemoryRouter>
                <Onboarding />
            </MemoryRouter>
        );
        await waitFor(() => {
            expect(screen.getByText(/name your organization/i)).toBeInTheDocument();
        });
        fireEvent.change(screen.getByPlaceholderText('e.g. Acme Corp'), {
            target: { value: 'Acme' },
        });
        fireEvent.click(screen.getByText('Continue →'));
        expect(await screen.findByText(/12-digit AWS management account ID/i)).toBeInTheDocument();
        expect(client.put).not.toHaveBeenCalled();
    });

    it('saves business name and MBA id via PUT /tenant', async () => {
        render(
            <MemoryRouter>
                <Onboarding />
            </MemoryRouter>
        );
        await waitFor(() => screen.getByPlaceholderText('e.g. Acme Corp'));
        fireEvent.change(screen.getByPlaceholderText('e.g. Acme Corp'), {
            target: { value: 'Acme' },
        });
        fireEvent.change(screen.getByPlaceholderText('12-digit account ID'), {
            target: { value: '123456789012' },
        });
        fireEvent.click(screen.getByText('Continue →'));
        await waitFor(() => {
            expect(client.put).toHaveBeenCalledWith('/tenant', {
                businessName: 'Acme',
                mbaAccountId: '123456789012',
            });
        });
        expect(screen.getByText(/Deploy the management role/i)).toBeInTheDocument();
    });

    it('warns when the org has more than one account and persists SSO skip', async () => {
        client.get.mockImplementation(async (path) => {
            if (path === '/connections') return [];
            if (String(path).startsWith('/organization/')) {
                return {
                    structure: [{
                        type: 'ROOT',
                        children: [
                            { type: 'ACCOUNT', id: '1' },
                            { type: 'ACCOUNT', id: '2' },
                        ],
                    }],
                };
            }
            return {};
        });
        client.post.mockResolvedValue({ id: 'conn-1' });

        render(
            <MemoryRouter>
                <Onboarding />
            </MemoryRouter>
        );
        await waitFor(() => screen.getByPlaceholderText('e.g. Acme Corp'));
        fireEvent.change(screen.getByPlaceholderText('e.g. Acme Corp'), {
            target: { value: 'Acme' },
        });
        fireEvent.change(screen.getByPlaceholderText('12-digit account ID'), {
            target: { value: '123456789012' },
        });
        fireEvent.click(screen.getByText('Continue →'));
        await waitFor(() => screen.getByText(/I've deployed the stack/i));
        fireEvent.click(screen.getByText(/I've deployed the stack/i));

        fireEvent.change(screen.getByPlaceholderText(/arn:aws:iam::123456789012:role\/FleetMarshalRole/), {
            target: { value: 'arn:aws:iam::123456789012:role/FleetMarshalRole' },
        });
        fireEvent.click(screen.getByRole('button', { name: /Connect & Validate/i }));

        expect(await screen.findByText(/0 Accounts Found/i)).toBeInTheDocument();
        expect(screen.getAllByText(/IAM setup/i).length).toBeGreaterThan(0);
        fireEvent.click(screen.getByText(/Skip for now/i));

        expect(await screen.findByText(/Single sign-on/i)).toBeInTheDocument();
        fireEvent.click(screen.getByText(/Continue to first scan/i));
        await waitFor(() => {
            expect(client.put).toHaveBeenCalledWith('/tenant', expect.objectContaining({
                ssoStatus: 'skipped',
                loggingStatus: 'skipped',
            }));
        });
        expect(screen.getByText(/Run your first scan/i)).toBeInTheDocument();
    });
});
