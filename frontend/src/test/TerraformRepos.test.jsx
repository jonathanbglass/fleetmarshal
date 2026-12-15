import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import TerraformRepos from '../pages/TerraformRepos';

vi.mock('../api/client', () => ({
    client: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
    },
}));

vi.mock('../App', () => {
    const React = require('react');
    return {
        ProfileContext: React.createContext({ role: 'Admin', email: 'admin@test.com' }),
    };
});

import { client } from '../api/client';
import { ProfileContext } from '../App';

const CONNECTED = {
    id: 'repo-1',
    repo: 'example-org/infra',
    branch: 'main',
    mode: 'adopt',
    status: 'ready',
    stateBucket: 'example-tf-state',
    pipeline: {
        mode: 'adopt',
        engines: [{
            kind: 'github_actions',
            paths: ['.github/workflows/terraform.yml'],
            runsTerraform: true,
            summary: 'GitHub Actions runs Terraform.',
        }],
        roots: [{
            path: 'infra/network',
            tool: 'terraform',
            backend: { type: 's3' },
            statePlan: 'reuse',
        }],
        undetermined: ['Could not tell which AWS account infra/network applies to.'],
    },
};

describe('Terraform repositories', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        client.get.mockResolvedValue([CONNECTED]);
        client.post.mockResolvedValue({});
    });

    it('shows the detected CI and can preview a pull request without opening one', async () => {
        client.post.mockResolvedValue({
            proposal: {
                dryRun: true,
                files: ['.github/workflows/fleetmarshal-plan.yml'],
            },
        });
        render(<TerraformRepos />);
        expect(await screen.findAllByText('example-org/infra')).not.toHaveLength(0);
        expect(screen.getByText(/github_actions/)).toBeInTheDocument();
        expect(screen.getAllByText(/infra\/network/).length).toBeGreaterThan(0);
        expect(screen.getByText(/Could not tell which AWS account/)).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Preview files' }));
        await waitFor(() => {
            expect(client.post).toHaveBeenCalledWith(
                '/terraform-repos/repo-1/propose',
                expect.objectContaining({ dryRun: true }),
            );
        });
        expect(await screen.findByText('.github/workflows/fleetmarshal-plan.yml')).toBeInTheDocument();
        expect(screen.getByText(/No pull request was opened/)).toBeInTheDocument();
    });

    it('opens a pull request and shows the URL', async () => {
        client.post.mockResolvedValue({
            proposal: {
                pullRequest: { prUrl: 'https://github.com/example-org/infra/pull/4', prNumber: 4 },
            },
        });
        render(<TerraformRepos />);
        await screen.findAllByText('example-org/infra');
        fireEvent.click(screen.getByRole('button', { name: 'Open pull request' }));
        await waitFor(() => {
            expect(client.post).toHaveBeenCalledWith(
                '/terraform-repos/repo-1/propose',
                expect.objectContaining({ dryRun: false }),
            );
        });
        expect(await screen.findByText(/https:\/\/github.com\/example-org\/infra\/pull\/4/)).toBeInTheDocument();
    });

    it('lets an admin connect a repository', async () => {
        client.get.mockResolvedValueOnce([]).mockResolvedValue([CONNECTED]);
        client.post.mockResolvedValue(CONNECTED);
        render(<TerraformRepos />);
        expect(await screen.findByText(/No Terraform repositories connected/)).toBeInTheDocument();
        fireEvent.change(screen.getByPlaceholderText('owner/name'), { target: { value: 'example-org/infra' } });
        fireEvent.click(screen.getByRole('radio', { name: /Adopt/ }));
        fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
        await waitFor(() => {
            expect(client.post).toHaveBeenCalledWith('/terraform-repos', expect.objectContaining({
                repo: 'example-org/infra',
                mode: 'adopt',
            }));
        });
    });

    it('saves a mode change before the next proposal', async () => {
        client.put.mockResolvedValue({ ...CONNECTED, mode: 'coexist' });
        client.get.mockResolvedValueOnce([CONNECTED]).mockResolvedValue([{ ...CONNECTED, mode: 'coexist' }]);
        render(<TerraformRepos />);
        await screen.findAllByText('example-org/infra');
        fireEvent.change(screen.getByLabelText(/Mode for the next proposal/), { target: { value: 'coexist' } });
        await waitFor(() => {
            expect(client.put).toHaveBeenCalledWith('/terraform-repos/repo-1', { mode: 'coexist' });
        });
    });

    it('hides connect and propose actions from a viewer', async () => {
        render(
            <ProfileContext.Provider value={{ role: 'Viewer', email: 'viewer@test.com' }}>
                <TerraformRepos />
            </ProfileContext.Provider>,
        );
        expect(await screen.findAllByText('example-org/infra')).not.toHaveLength(0);
        expect(screen.queryByRole('button', { name: 'Connect' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Open pull request' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Disconnect' })).not.toBeInTheDocument();
    });
});
