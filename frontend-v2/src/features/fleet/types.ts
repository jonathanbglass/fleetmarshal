export type DataSource = 'api' | 'mock'

export type SourceItem = {
  label: string
  source: DataSource
  detail: string
}

/** GET /connections item, after public_connection(). */
export type Connection = {
  id: string
  name: string
  roleArn?: string
  orgId?: string
  externalId?: string
  isControlTower?: boolean
  status?: string
  lastScan?: number | null
  createdAt?: number
  complianceScore?: number
  totalAccounts?: number
  reachableAccounts?: number
  scanStatus?: string
}

/** GET /settings item. */
export type ApprovedSetting = {
  id: string
  category: string
  name: string
  description: string
  severity: string
  reference: string
  docUrl?: string
}

/** One row of GET /scan/{id} details[]. */
export type ScanDetail = {
  id: string
  status?: string
  findings?: string[]
  totalAccounts?: number
  reachableAccounts?: number
}

/** GET /scan/{id} body. */
export type ScanRecord = {
  connectionId?: string
  scanId?: string
  timestamp?: number
  score?: number
  organizationName?: string
  details?: ScanDetail[]
}

/** GET /scan-history/{id} history[]. Needs a tenant, so the chart is mocked. */
export type ScanHistoryPoint = {
  scanId: string
  score: number
  timestamp: number
  scanType: string
  connectionId: string
  connectionName: string
}

export type FindingRow = {
  id: string
  settingId: string
  name: string
  category: string
  severity: string
  description: string
  status: string
  findings: string
  connectionId: string
  connectionName: string
  totalAccounts: number
  reachableAccounts: number
}

/**
 * Flattened ACCOUNT node from GET /organization/{id} structure[].
 * That call assumes a customer role, so these rows stay mocked.
 */
export type OrgAccount = {
  id: string
  name: string
  email: string
  status: string
  type: 'ACCOUNT'
  parentId: string
  parentName: string
  organizationId: string
  organizationName: string
  reachable: boolean
}

/** GET /policy/history/{orgId} commits[]. */
export type PolicyCommit = {
  sha: string
  message: string
  author: string
  date: string
  orgId: string
}

/** GET /audit item. */
export type AuditEntry = {
  tenantId: string
  timestamp: string
  action: string
  details: string
  userEmail: string
  result: string
  createdAt: string
  connectionId?: string
  category?: string
}

export type FleetData = {
  connections: Connection[]
  settings: ApprovedSetting[]
  findings: FindingRow[]
  accounts: OrgAccount[]
  commits: PolicyCommit[]
  audit: AuditEntry[]
  history: ScanHistoryPoint[]
  sources: SourceItem[]
}
