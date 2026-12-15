import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AppSidebar from '../components/AppSidebar';

function renderSidebar(profile) {
    return render(
        <MemoryRouter>
            <AppSidebar
                profile={profile}
                user={{ username: 'u@test.com' }}
                onSignOut={() => {}}
            />
        </MemoryRouter>,
    );
}

describe('AppSidebar', () => {
    it('shows grouped core links for all users', () => {
        renderSidebar({ role: 'Viewer', email: 'v@test.com', businessName: 'Acme' });
        expect(screen.getByText('Overview')).toBeInTheDocument();
        expect(screen.getByText('Organizations')).toBeInTheDocument();
        expect(screen.getByText('Governance')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Dashboard' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Connections' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Terraform' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Approved Settings' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Docs' })).toBeInTheDocument();
        expect(screen.queryByText('Admin')).not.toBeInTheDocument();
        expect(screen.queryByRole('link', { name: 'Billing' })).not.toBeInTheDocument();
    });

    it('shows Admin section only for Admins, in logical order', () => {
        renderSidebar({ role: 'Admin', email: 'a@test.com' });
        expect(screen.getByRole('link', { name: 'Org Structure' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Migrate' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Invite Users' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Audit Log' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Billing' })).toBeInTheDocument();

        const links = screen.getAllByRole('link').map((el) => el.textContent);
        const orgIdx = links.indexOf('Connections');
        const structureIdx = links.indexOf('Org Structure');
        const migrateIdx = links.indexOf('Migrate');
        expect(orgIdx).toBeLessThan(structureIdx);
        expect(structureIdx).toBeLessThan(migrateIdx);
    });
});
