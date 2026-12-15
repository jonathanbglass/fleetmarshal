const STACK_NAME = 'FleetMarshal-AccountBootstrap';

function encode(value) {
    return encodeURIComponent(value);
}

export function suggestLogsBucket(stateBucket) {
    const candidate = `${stateBucket}-logs`;
    if (candidate.length > 63) {
        return '';
    }
    return candidate;
}

export function quickCreateUrl({
    region = 'us-east-1',
    templateUrl = '',
    githubOrg = '',
    githubRepo = '',
    stateBucket = '',
    accessLogsBucket = '',
    installerPrincipalArn = '',
    externalId = '',
    createOidc = 'true',
    createInstallerRole = 'true',
    deployRoleName = 'fleetmarshal-github-deploy',
    installerRoleName = 'FleetMarshalInstaller',
    stateKey = 'fleetmarshal/terraform.tfstate',
} = {}) {
    if (!templateUrl.startsWith('https://') || templateUrl.includes(' ')) {
        return { url: '', error: 'Template URL must be https.' };
    }
    if (!githubOrg || !githubRepo || !stateBucket || !region) {
        return { url: '', error: 'Owner, repository, region, and state bucket are required.' };
    }
    const logs = accessLogsBucket || suggestLogsBucket(stateBucket);
    if (!logs) {
        return { url: '', error: 'Choose an access log bucket. The state bucket name has no room for -logs.' };
    }
    if (createInstallerRole === 'true' && (!installerPrincipalArn || !externalId)) {
        return { url: '', error: 'Installer role ARN and external id are required when the installer role is created.' };
    }
    const pairs = [
        ['templateURL', templateUrl],
        ['stackName', STACK_NAME],
        ['param_GitHubOrg', githubOrg],
        ['param_GitHubRepo', githubRepo],
        ['param_StateBucketName', stateBucket],
        ['param_AccessLogsBucketName', logs],
        ['param_StateKey', stateKey],
        ['param_DeployRoleName', deployRoleName],
        ['param_CreateOidcProvider', createOidc],
        ['param_CreateInstallerRole', createInstallerRole],
        ['param_InstallerRoleName', installerRoleName],
        ['param_InstallerPrincipalArn', installerPrincipalArn],
        ['param_ExternalId', externalId],
    ];
    const query = pairs.map(([key, value]) => `${encode(key)}=${encode(value)}`).join('&');
    return {
        url: `https://console.aws.amazon.com/cloudformation/home?region=${encode(region)}#/stacks/quickcreate?${query}`,
        error: '',
    };
}

export const HANDOFF_VARIABLES = [
    ['AWS_DEPLOY_ROLE_ARN', 'Deploy role from the stack'],
    ['AWS_REGION', 'Stack region'],
    ['TF_STATE_BUCKET', 'State bucket'],
    ['TF_STATE_KEY', 'fleetmarshal/terraform.tfstate'],
    ['TF_STATE_KMS_KEY_ARN', 'State KMS key'],
    ['BILLING_ENABLED', 'false'],
    ['ENABLE_GOOGLE_IDP', 'false'],
];
