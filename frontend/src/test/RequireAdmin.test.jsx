import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import RequireAdmin from '../components/RequireAdmin';

function renderAt(path, profile) {
    return render(
        <MemoryRouter initialEntries={[path]}>
            <Routes>
                <Route path="/dashboard" element={<div>Dashboard page</div>} />
                <Route
                    path="/org-structure"
                    element={(
                        <RequireAdmin profile={profile}>
                            <div>Org Structure page</div>
                        </RequireAdmin>
                    )}
                />
            </Routes>
        </MemoryRouter>,
    );
}

describe('RequireAdmin', () => {
    it('shows loading and stays on path while profile is null (reload race)', () => {
        renderAt('/org-structure', null);
        expect(screen.getByRole('status')).toHaveTextContent('Loading...');
        expect(screen.queryByText('Dashboard page')).not.toBeInTheDocument();
        expect(screen.queryByText('Org Structure page')).not.toBeInTheDocument();
    });

    it('renders Admin children after profile loads', () => {
        renderAt('/org-structure', { role: 'Admin', email: 'a@test.com' });
        expect(screen.getByText('Org Structure page')).toBeInTheDocument();
        expect(screen.queryByText('Dashboard page')).not.toBeInTheDocument();
    });

    it('redirects non-Admin to dashboard once profile is known', () => {
        renderAt('/org-structure', { role: 'Viewer', email: 'v@test.com' });
        expect(screen.getByText('Dashboard page')).toBeInTheDocument();
        expect(screen.queryByText('Org Structure page')).not.toBeInTheDocument();
    });
});
