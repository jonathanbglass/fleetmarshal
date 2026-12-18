import catalog from './mock-settings.json'
import type {
  ApprovedSetting,
  AuditEntry,
  Connection,
  FindingRow,
  OrgAccount,
  PolicyCommit,
  ScanHistoryPoint,
} from './types'

export const mockSettings = catalog as ApprovedSetting[]

const at = (iso: string) => Math.floor(Date.parse(iso) / 1000)

export const mockConnections: Connection[] = [
  {
    id: 'conn-example-platform',
    name: 'Example platform org',
    orgId: 'o-exampleorg1',
    isControlTower: true,
    status: 'Connected',
    lastScan: at('2026-12-14T16:30:00Z'),
    createdAt: at('2026-10-02T12:00:00Z'),
    complianceScore: 82,
    totalAccounts: 6,
    reachableAccounts: 6,
    roleArn: 'arn:aws:iam::000000000000:role/FleetMarshalRole',
  },
  {
    id: 'conn-example-sandbox',
    name: 'Example sandbox org',
    orgId: 'o-exampleorg2',
    isControlTower: false,
    status: 'Connected',
    lastScan: at('2026-12-11T09:15:00Z'),
    createdAt: at('2026-11-01T12:00:00Z'),
    complianceScore: 61,
    totalAccounts: 3,
    reachableAccounts: 2,
    roleArn: 'arn:aws:iam::000000000000:role/FleetMarshalRole',
  },
  {
    id: 'conn-example-new',
    name: 'Example new connection',
    orgId: 'o-exampleorg3',
    isControlTower: false,
    status: 'Connected',
    lastScan: null,
    createdAt: at('2026-12-16T18:00:00Z'),
    roleArn: 'arn:aws:iam::000000000000:role/FleetMarshalRole',
  },
]

const failingNotes: Record<string, string> = {
  'iam-2': 'MFA is not enabled on the root user.',
  'iam-3': 'Two IAM users with console access do not have MFA.',
  'iam-8': 'Long-lived IAM users are still in use.',
  'storage-1': 'Block public access is off on one bucket.',
  'network-2': 'A security group allows unrestricted SSH.',
  'logging-1': 'CloudTrail is not enabled in every Region.',
  'org-2': 'No SCP denies leaving the organization.',
  'monitor-2': 'GuardDuty is not enabled.',
  'db-2': 'An RDS instance is publicly accessible.',
  'bedrock-3': 'No organization Bedrock policy is attached.',
  'account-1': 'The SECURITY alternate contact is empty.',
}

export function buildFindings(
  settings: ApprovedSetting[],
  connections: Connection[]
): FindingRow[] {
  const scanned = connections.filter((conn) => conn.lastScan)
  const rows: FindingRow[] = []
  for (const conn of scanned) {
    const total = conn.totalAccounts ?? 0
    const reachable = conn.reachableAccounts ?? 0
    for (const setting of settings) {
      const note = failingNotes[setting.id]
      // Sandbox fails a smaller set so the two orgs do not look identical.
      const failed =
        !!note &&
        (conn.id !== 'conn-example-sandbox' ||
          ['iam-2', 'storage-1', 'network-2', 'logging-1', 'monitor-2'].includes(
            setting.id
          ))
      rows.push({
        id: `${conn.id}:${setting.id}`,
        settingId: setting.id,
        name: setting.name,
        category: setting.category,
        severity: setting.severity,
        description: setting.description,
        status: failed ? 'Non-Compliant' : 'Compliant',
        findings: failed ? note : '',
        connectionId: conn.id,
        connectionName: conn.name,
        totalAccounts: total,
        reachableAccounts: reachable,
      })
    }
  }
  return rows
}

export const mockAccounts: OrgAccount[] = [
  account('000000000001', 'Example management', 'mgmt@example.com', 'r-ex01', 'Root', 'o-exampleorg1', 'Example platform org', true),
  account('000000000002', 'Example security', 'security@example.com', 'ou-ex01-sec', 'Security', 'o-exampleorg1', 'Example platform org', true),
  account('000000000003', 'Example log archive', 'logs@example.com', 'ou-ex01-sec', 'Security', 'o-exampleorg1', 'Example platform org', true),
  account('000000000004', 'Example workloads', 'workloads@example.com', 'ou-ex01-app', 'Workloads', 'o-exampleorg1', 'Example platform org', true),
  account('000000000005', 'Example sandbox mgmt', 'sandbox-mgmt@example.com', 'r-ex02', 'Root', 'o-exampleorg2', 'Example sandbox org', true),
  account('000000000006', 'Example sandbox app', 'sandbox-app@example.com', 'ou-ex02-app', 'Workloads', 'o-exampleorg2', 'Example sandbox org', false),
  account('000000000007', 'Example shared services', 'shared@example.com', 'ou-ex01-share', 'Shared', 'o-exampleorg1', 'Example platform org', true),
  account('000000000008', 'Example suspended', 'suspended@example.com', 'ou-ex02-app', 'Workloads', 'o-exampleorg2', 'Example sandbox org', false, 'SUSPENDED'),
]

function account(
  id: string,
  name: string,
  email: string,
  parentId: string,
  parentName: string,
  organizationId: string,
  organizationName: string,
  reachable: boolean,
  status = 'ACTIVE'
): OrgAccount {
  return {
    id,
    name,
    email,
    status,
    type: 'ACCOUNT',
    parentId,
    parentName,
    organizationId,
    organizationName,
    reachable,
  }
}

export const mockCommits: PolicyCommit[] = [
  {
    sha: 'a1b2c3d',
    message: 'Enable GuardDuty and root MFA for example platform org',
    author: 'Example operator',
    date: '2026-12-14T16:40:00Z',
    orgId: 'o-exampleorg1',
  },
  {
    sha: 'e4f5a6b',
    message: 'Block public S3 access on example sandbox org',
    author: 'Example operator',
    date: '2026-12-11T09:20:00Z',
    orgId: 'o-exampleorg2',
  },
  {
    sha: 'c7d8e9f',
    message: 'Add region-restrict SCP for example platform org',
    author: 'Example operator',
    date: '2026-12-02T13:05:00Z',
    orgId: 'o-exampleorg1',
  },
  {
    sha: '1a2b3c4',
    message: 'Weekly drift check: CloudTrail trail missing in one Region',
    author: 'FleetMarshal drift',
    date: '2026-11-30T06:00:00Z',
    orgId: 'o-exampleorg1',
  },
]

export const mockAudit: AuditEntry[] = [
  entry('2026-12-14T16:45:00+00:00', 'scan_completed', 'scan', 'success', 'conn-example-platform', 'Scan finished with score 82.'),
  entry('2026-12-14T16:42:00+00:00', 'remediate', 'remediation', 'success', 'conn-example-platform', 'Applied iam-2 on the management account.'),
  entry('2026-12-14T16:40:00+00:00', 'policy_apply', 'remediation', 'success', 'conn-example-platform', 'Committed terraform.tfvars for o-exampleorg1.'),
  entry('2026-12-11T09:16:00+00:00', 'scan_completed', 'scan', 'success', 'conn-example-sandbox', 'Scan finished with score 61.'),
  entry('2026-12-16T18:05:00+00:00', 'connection_created', 'connection', 'success', 'conn-example-new', 'Recorded a new organization connection.'),
  entry('2026-12-11T09:30:00+00:00', 'revert', 'remediation', 'dry_run', 'conn-example-sandbox', 'Previewed a revert of storage-1. Nothing was changed.'),
]

function entry(
  createdAt: string,
  action: string,
  category: string,
  result: string,
  connectionId: string,
  details: string
): AuditEntry {
  return {
    tenantId: 'tenant-example',
    timestamp: `${createdAt}#00000000-0000-4000-8000-${action.length.toString().padStart(12, '0')}`,
    action,
    details: JSON.stringify({ message: details }),
    userEmail: 'operator@example.com',
    result,
    createdAt,
    connectionId,
    category,
  }
}

const historySeries: Array<{ id: string; name: string; scores: number[] }> = [
  { id: 'conn-example-platform', name: 'Example platform org', scores: [74, 76, 79, 80, 82] },
  { id: 'conn-example-sandbox', name: 'Example sandbox org', scores: [55, 58, 57, 60, 61] },
]

const historyDays = [
  '2026-11-16T12:00:00Z',
  '2026-11-23T12:00:00Z',
  '2026-11-30T12:00:00Z',
  '2026-12-07T12:00:00Z',
  '2026-12-14T12:00:00Z',
]

export const mockHistory: ScanHistoryPoint[] = historySeries.flatMap((org) =>
  historyDays.map((iso, index) => ({
    scanId: `scan-example-${org.id}-${index}`,
    score: org.scores[index],
    timestamp: at(iso),
    scanType: index === historyDays.length - 1 ? 'manual' : 'scheduled',
    connectionId: org.id,
    connectionName: org.name,
  }))
)

export const mockFindings = buildFindings(mockSettings, mockConnections)
