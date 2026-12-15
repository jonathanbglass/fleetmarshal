import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

// Mock the API client before importing Dashboard
vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
    },
}));

import Dashboard from '../pages/Dashboard';
import { client } from '../api/client';

async function renderDashboard() {
    let result;
    await act(async () => {
        result = render(
            <MemoryRouter>
                <Dashboard />
            </MemoryRouter>
        );
    });
    return result;
}

describe('Dashboard', () => {
    beforeEach(() => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        // Default mocks — profile returns empty, connections returns empty
        client.get.mockImplementation((endpoint) => {
            if (endpoint === '/profile') return Promise.resolve({});
            if (endpoint === '/connections') return Promise.resolve([]);
            return Promise.resolve({});
        });
        client.post.mockResolvedValue({ success: true });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    describe('loading state', () => {
        it('shows loading message before data resolves', () => {
            // Make connections never resolve to keep loading state
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') return Promise.resolve({});
                if (endpoint === '/connections') return new Promise(() => { });
                return Promise.resolve({});
            });
            // Use sync render to capture loading state before promises settle
            render(
                <MemoryRouter>
                    <Dashboard />
                </MemoryRouter>
            );
            expect(screen.getByText('Loading dashboard...')).toBeInTheDocument();
        });
    });

    describe('empty state', () => {
        it('shows empty state when no connections', async () => {
            await renderDashboard();
            expect(screen.getByText('No AWS Organizations connected.')).toBeInTheDocument();
        });

        it('has a link to add the first organization', async () => {
            await renderDashboard();
            const link = screen.getByRole('link', { name: /add your first organization/i });
            expect(link).toHaveAttribute('href', '/onboarding');
        });
    });

    describe('with connections', () => {
        const mockConnections = [
            {
                id: 'conn-1',
                name: 'Production Org',
                complianceScore: 85,
                lastScan: 1700000000,
                totalAccounts: 10,
                reachableAccounts: 8,
                isControlTower: false,
            },
            {
                id: 'conn-2',
                name: 'Dev Org',
                complianceScore: 50,
                lastScan: 1699000000,
                totalAccounts: 3,
                reachableAccounts: 3,
                isControlTower: true,
            },
        ];

        beforeEach(() => {
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') return Promise.resolve({ businessName: 'Acme Corp' });
                if (endpoint === '/connections') return Promise.resolve(mockConnections);
                return Promise.resolve({});
            });
        });

        it('shows the business name in the heading', async () => {
            await renderDashboard();
            expect(screen.getByText('Acme Corp Dashboard')).toBeInTheDocument();
        });

        it('displays organization cards', async () => {
            await renderDashboard();
            expect(screen.getByText('Production Org')).toBeInTheDocument();
            // Dev Org appears in both the card and the "Needs Attention" section
            expect(screen.getAllByText('Dev Org').length).toBeGreaterThanOrEqual(1);
        });

        it('shows compliance scores', async () => {
            await renderDashboard();
            expect(screen.getByText('85%')).toBeInTheDocument();
            expect(screen.getByText('50%')).toBeInTheDocument();
        });

        it('shows Control Tower badge for CT orgs', async () => {
            await renderDashboard();
            expect(screen.getByText('Control Tower')).toBeInTheDocument();
            expect(screen.getByText('Standard')).toBeInTheDocument();
        });

        it('shows account counts', async () => {
            await renderDashboard();
            expect(screen.getByText('Accounts Found: 10')).toBeInTheDocument();
            expect(screen.getByText('8 Reachable')).toBeInTheDocument();
        });

        it('computes and shows global avg compliance', async () => {
            await renderDashboard();
            // Avg of 85 and 50 = 68 (rounded)
            expect(screen.getByText('68%')).toBeInTheDocument();
        });

        it('identifies the worst org in Needs Attention', async () => {
            await renderDashboard();
            expect(screen.getByText('Needs Attention')).toBeInTheDocument();
            expect(screen.getByText('50% compliant')).toBeInTheDocument();
        });

        it('shows total accounts metric', async () => {
            await renderDashboard();
            expect(screen.getByText('13')).toBeInTheDocument(); // 10 + 3
        });

        it('uses a 5-column metrics grid when resources are present', async () => {
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') return Promise.resolve({ businessName: 'Acme Corp' });
                if (endpoint === '/connections') return Promise.resolve(mockConnections);
                if (endpoint.startsWith('/assets/summary')) {
                    return Promise.resolve({ available: true, totalResources: 1200, uniqueTypes: 14 });
                }
                return Promise.resolve({});
            });
            await renderDashboard();
            await waitFor(() => {
                expect(screen.getByText('Total Resources')).toBeInTheDocument();
            });
            const bar = screen.getByTestId('dashboard-metrics');
            expect(bar).toHaveAttribute('data-metric-count', '5');
            expect(bar.className).toMatch(/lg:grid-cols-5/);
            expect(bar.className).not.toMatch(/md:grid-cols-4/);
        });

        it('shows export CSV button', async () => {
            await renderDashboard();
            expect(screen.getByText(/Export CSV/)).toBeInTheDocument();
        });
    });

    describe('scan button behavior', () => {
        const mockConnection = {
            id: 'conn-1',
            name: 'Test Org',
            complianceScore: 75,
            lastScan: 1700000000,
            totalAccounts: 5,
            reachableAccounts: 5,
            isControlTower: false,
        };

        beforeEach(() => {
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') return Promise.resolve({});
                if (endpoint === '/connections') return Promise.resolve([mockConnection]);
                return Promise.resolve({});
            });
        });

        it('shows "Scan Now" initially', async () => {
            await renderDashboard();
            expect(screen.getByText('Scan Now')).toBeInTheDocument();
        });

        it('shows scanning state during scan', async () => {
            // Make scan never resolve
            client.post.mockReturnValue(new Promise(() => { }));
            await renderDashboard();
            await act(async () => {
                fireEvent.click(screen.getByText('Scan Now'));
            });
            expect(screen.getByText(/Scanning/)).toBeInTheDocument();
        });

        it('shows complete state after successful scan', async () => {
            vi.useFakeTimers();
            client.post.mockResolvedValue({ scanStatus: 'scanning' });
            // Mock the polling response
            const origGet = client.get.getMockImplementation();
            client.get.mockImplementation((endpoint) => {
                if (endpoint.startsWith('/scan-status/')) {
                    return Promise.resolve({
                        scanStatus: 'complete',
                        complianceScore: 80,
                        lastScan: 1700000100,
                        totalAccounts: 5,
                        reachableAccounts: 5,
                    });
                }
                return origGet(endpoint);
            });
            await renderDashboard();
            await act(async () => {
                fireEvent.click(screen.getByText('Scan Now'));
            });
            // Advance past the 3s polling delay
            await act(async () => {
                vi.advanceTimersByTime(3500);
            });
            expect(screen.getByText(/Complete/)).toBeInTheDocument();
            vi.useRealTimers();
        });

        it('disables button during scan', async () => {
            client.post.mockReturnValue(new Promise(() => { }));
            await renderDashboard();
            const button = screen.getByText('Scan Now').closest('button');
            await act(async () => {
                fireEvent.click(button);
            });
            expect(button).toBeDisabled();
        });
    });

    describe('N/A compliance score', () => {
        it('shows N/A when no compliance score exists', async () => {
            const unscannedConn = { id: 'conn-x', name: 'Unscanned Org' };
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') return Promise.resolve({});
                if (endpoint === '/connections') return Promise.resolve([unscannedConn]);
                return Promise.resolve({});
            });
            await renderDashboard();
            expect(screen.getByText('N/A')).toBeInTheDocument();
        });

        it('shows Never when no lastScan exists', async () => {
            const unscannedConn = { id: 'conn-x', name: 'Unscanned Org' };
            client.get.mockImplementation((endpoint) => {
                if (endpoint === '/profile') return Promise.resolve({});
                if (endpoint === '/connections') return Promise.resolve([unscannedConn]);
                return Promise.resolve({});
            });
            await renderDashboard();
            expect(screen.getByText('Never')).toBeInTheDocument();
        });
    });
});
