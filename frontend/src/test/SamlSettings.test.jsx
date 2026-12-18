import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
        delete: vi.fn(),
    },
}));

import SamlSettings from '../pages/SamlSettings';
import { client } from '../api/client';

const pending = {
    idps: [{
        idpName: 'SAML-example-com',
        displayName: 'Example SSO',
        emailDomain: 'example.com',
        verificationStatus: 'pending',
        dnsName: '_fleetmarshal-challenge.example.com',
        dnsValue: 'fleetmarshal-domain-verification=token',
    }],
    acsUrl: 'https://example.auth.example.com/saml2/idpresponse',
    entityId: 'urn:amazon:cognito:sp:pool',
};

function renderPage() {
    return render(
        <MemoryRouter>
            <SamlSettings />
        </MemoryRouter>
    );
}

describe('SamlSettings domain verification', () => {
    beforeEach(() => {
        client.get.mockReset();
        client.post.mockReset();
    });

    it('shows the TXT challenge and verifies a pending domain', async () => {
        client.get
            .mockResolvedValueOnce(pending)
            .mockResolvedValueOnce({
                ...pending,
                idps: [{ ...pending.idps[0], verificationStatus: 'verified' }],
            });
        client.post.mockResolvedValue({
            verificationStatus: 'verified',
            message: 'Domain verified. Users at this domain can sign in with SSO.',
        });

        renderPage();

        expect(await screen.findByText('Pending DNS verification')).toBeInTheDocument();
        expect(screen.getByText('Name: _fleetmarshal-challenge.example.com')).toBeInTheDocument();
        expect(screen.getByText('Value: fleetmarshal-domain-verification=token')).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Verify domain' }));

        await waitFor(() => {
            expect(client.post).toHaveBeenCalledWith(
                '/admin/saml/idp/SAML-example-com/verify',
                {},
            );
        });
        expect(await screen.findByText('Verified')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Verify domain' })).not.toBeInTheDocument();
    });

    it('does not offer verification for a domain that is already verified', async () => {
        client.get.mockResolvedValue({
            ...pending,
            idps: [{ ...pending.idps[0], verificationStatus: 'verified' }],
        });

        renderPage();

        expect(await screen.findByText('Verified')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Verify domain' })).not.toBeInTheDocument();
        expect(screen.queryByText(/Publish this TXT record/)).not.toBeInTheDocument();
    });
});
