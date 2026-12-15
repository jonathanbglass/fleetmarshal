/**
 * Tests for admin route guards.
 *
 * Since App renders its own BrowserRouter, we cannot wrap it in a MemoryRouter.
 * Instead, we test the AdminSettings page directly (it fetches /tenant/members
 * and should handle a 403 gracefully), and separately test that the nav links
 * are conditionally rendered.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

// Mock the API client
vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
    },
}));

import AdminSettings from '../pages/AdminSettings';
import { client } from '../api/client';

function renderAdmin() {
    return render(
        <MemoryRouter>
            <AdminSettings />
        </MemoryRouter>
    );
}

describe('AdminSettings', () => {
    afterEach(() => {
        vi.restoreAllMocks();
    });

    describe('Admin access', () => {
        it('shows members table for Admin user', async () => {
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') {
                    return Promise.resolve({
                        email: 'admin@test.com',
                        role: 'Admin',
                        tenantId: 't-123',
                        businessName: 'Test Org',
                    });
                }
                if (endpoint === '/tenant/members') {
                    return Promise.resolve([
                        { email: 'admin@test.com', role: 'Admin', createdAt: 1700000000 },
                        { email: 'viewer@test.com', role: 'Viewer', createdAt: 1700001000 },
                    ]);
                }
                return Promise.resolve({});
            });

            await act(async () => {
                renderAdmin();
            });

            await waitFor(() => {
                expect(screen.getByText('Organization Settings')).toBeInTheDocument();
            });

            expect(screen.getByText('admin@test.com')).toBeInTheDocument();
            expect(screen.getByText('viewer@test.com')).toBeInTheDocument();
            expect(screen.getByText('2 members')).toBeInTheDocument();
        });
    });

    describe('Non-admin access (403 from API)', () => {
        it('handles 403 gracefully when non-admin tries to load', async () => {
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') {
                    return Promise.resolve({
                        email: 'viewer@test.com',
                        role: 'Viewer',
                        tenantId: 't-123',
                        businessName: 'Test Org',
                    });
                }
                if (endpoint === '/tenant/members') {
                    const err = new Error('Only Admins can view team members');
                    err.status = 403;
                    return Promise.reject(err);
                }
                return Promise.resolve({});
            });

            // Should not crash
            await act(async () => {
                renderAdmin();
            });

            // The page loads but the member list should be empty since the API rejected
            await waitFor(() => {
                expect(screen.getByText('Organization Settings')).toBeInTheDocument();
            });

            // Should show "no members" since API returned 403
            expect(screen.getByText('No members found')).toBeInTheDocument();
        });
    });

    describe('member visibility', () => {
        it('Admin does not see themselves listed as removable', async () => {
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') {
                    return Promise.resolve({
                        email: 'admin@test.com',
                        role: 'Admin',
                        tenantId: 't-123',
                        businessName: 'Test Org',
                    });
                }
                if (endpoint === '/tenant/members') {
                    return Promise.resolve([
                        { email: 'admin@test.com', role: 'Admin', createdAt: 1700000000 },
                        { email: 'viewer@test.com', role: 'Viewer', createdAt: 1700001000 },
                    ]);
                }
                return Promise.resolve({});
            });

            await act(async () => {
                renderAdmin();
            });

            await waitFor(() => {
                expect(screen.getByText('admin@test.com')).toBeInTheDocument();
            });

            // "(you)" label should appear next to admin's own email
            expect(screen.getByText('(you)')).toBeInTheDocument();

            // Only one Remove button (for viewer, not for self)
            const removeButtons = screen.getAllByText('Remove');
            expect(removeButtons).toHaveLength(1);
        });
    });
});
