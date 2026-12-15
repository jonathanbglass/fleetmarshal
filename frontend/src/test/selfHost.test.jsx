import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import SelfHost from '../pages/SelfHost';
import { quickCreateUrl } from '../selfhost/quickCreate';

const input = {
    region: 'us-west-2',
    templateUrl: 'https://templates.example/fleetmarshal-account-bootstrap.json',
    githubOrg: 'acme',
    githubRepo: 'fleetmarshal',
    stateBucket: 'acme-fleetmarshal-state',
    installerPrincipalArn: 'arn:aws:iam::123456789012:role/Installer',
    externalId: 'external-id-value1',
};

describe('self-host quick create', () => {
    it('builds a console URL with the bootstrap parameters', () => {
        const { url, error } = quickCreateUrl(input);
        expect(error).toBe('');
        expect(url).toContain('region=us-west-2');
        expect(url).toContain('stackName=FleetMarshal-AccountBootstrap');
        expect(url).toContain('param_GitHubOrg=acme');
        expect(url).toContain('param_StateBucketName=acme-fleetmarshal-state');
        expect(url).toContain('param_AccessLogsBucketName=acme-fleetmarshal-state-logs');
        expect(url).toContain('param_CreateInstallerRole=true');
        expect(url).toContain('param_ExternalId=external-id-value1');
    });

    it('refuses a non-https template URL', () => {
        const { url, error } = quickCreateUrl({ ...input, templateUrl: 'http://templates.example/t.json' });
        expect(url).toBe('');
        expect(error).toMatch(/https/);
    });
});

describe('SelfHost page', () => {
    it('shows the launch link and keeps billing off', async () => {
        const user = userEvent.setup();
        render(
            <MemoryRouter>
                <SelfHost />
            </MemoryRouter>,
        );
        await user.type(screen.getByLabelText('Template URL'), input.templateUrl);
        await user.clear(screen.getByLabelText('Region'));
        await user.type(screen.getByLabelText('Region'), input.region);
        await user.type(screen.getByLabelText('GitHub owner'), input.githubOrg);
        await user.type(screen.getByLabelText('GitHub repository'), input.githubRepo);
        await user.type(screen.getByLabelText('State bucket'), input.stateBucket);
        await user.type(screen.getByLabelText('Installer principal ARN'), input.installerPrincipalArn);
        await user.type(screen.getByLabelText('External ID'), input.externalId);

        const link = screen.getByRole('link', { name: 'Launch bootstrap stack' });
        expect(link).toHaveAttribute('href', expect.stringContaining('param_GitHubOrg=acme'));
        expect(link).toHaveAttribute('href', expect.stringContaining('param_GitHubRepo=fleetmarshal'));
        expect(screen.getByRole('link', { name: /Download fleetmarshal-account-bootstrap/ })).toHaveAttribute(
            'href',
            '/cf/fleetmarshal-account-bootstrap.json',
        );
        expect(screen.getByText('BILLING_ENABLED').closest('tr')).toHaveTextContent('false');
        expect(screen.getByRole('heading', { name: '1. Read-only connection' })).toBeInTheDocument();
    });
});
