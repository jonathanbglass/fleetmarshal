import { useQuery } from '@tanstack/react-query'
import {
  buildFindings,
  mockAccounts,
  mockAudit,
  mockCommits,
  mockConnections,
  mockHistory,
  mockSettings,
} from './mock'
import type {
  ApprovedSetting,
  Connection,
  DataSource,
  FleetData,
  ScanDetail,
  ScanRecord,
  SourceItem,
} from './types'

const API_BASE = (
  import.meta.env.VITE_API_URL || 'http://localhost:3000'
).replace(/\/$/, '')

async function getJson<T>(path: string): Promise<T> {
  const ctrl = new AbortController()
  const timer = window.setTimeout(() => ctrl.abort(), 800)
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      signal: ctrl.signal,
      headers: { Accept: 'application/json' },
    })
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`)
    }
    return (await response.json()) as T
  } finally {
    window.clearTimeout(timer)
  }
}

function settingIds(settings: ApprovedSetting[]) {
  return new Set(settings.map((setting) => setting.id))
}

function usableDetails(details: ScanDetail[] | undefined, ids: Set<string>) {
  if (!details?.length) return false
  return details.some((detail) => ids.has(detail.id) && !!detail.status)
}

async function loadConnections(): Promise<{
  data: Connection[]
  source: DataSource
}> {
  try {
    const raw = await getJson<unknown>('/connections')
    if (!Array.isArray(raw)) throw new Error('expected an array')
    return { data: raw as Connection[], source: 'api' }
  } catch {
    return { data: mockConnections, source: 'mock' }
  }
}

async function loadSettings(): Promise<{
  data: ApprovedSetting[]
  source: DataSource
}> {
  try {
    const raw = await getJson<unknown>('/settings')
    if (!Array.isArray(raw) || raw.length === 0) throw new Error('empty catalog')
    return { data: raw as ApprovedSetting[], source: 'api' }
  } catch {
    return { data: mockSettings, source: 'mock' }
  }
}

async function loadFleet(): Promise<FleetData> {
  const [connectionsResult, settingsResult] = await Promise.all([
    loadConnections(),
    loadSettings(),
  ])
  const ids = settingIds(settingsResult.data)
  let findings = buildFindings(settingsResult.data, connectionsResult.data)
  let findingSource: DataSource = 'mock'
  let findingDetail =
    'Placeholder rows shaped like GET /scan/{id} details[], joined to the settings catalog.'

  if (connectionsResult.source === 'api') {
    const scans = await Promise.all(
      connectionsResult.data.map(async (conn) => {
        try {
          return await getJson<ScanRecord>(`/scan/${encodeURIComponent(conn.id)}`)
        } catch {
          return null
        }
      })
    )
    const matched = scans.filter(
      (scan): scan is ScanRecord => !!scan && usableDetails(scan.details, ids)
    )
    if (matched.length) {
      findingSource = 'api'
      findingDetail = 'GET /scan/{id} details joined to the settings catalog.'
      findings = matched.flatMap((scan) => {
        const conn = connectionsResult.data.find((item) => item.id === scan.connectionId)
        const name = scan.organizationName || conn?.name || 'Organization'
        return (scan.details ?? [])
          .filter((detail) => ids.has(detail.id))
          .map((detail) => {
            const setting = settingsResult.data.find((item) => item.id === detail.id)
            return {
              id: `${scan.connectionId}:${detail.id}`,
              settingId: detail.id,
              name: setting?.name ?? detail.id,
              category: setting?.category ?? '',
              severity: setting?.severity ?? '',
              description: setting?.description ?? '',
              status: detail.status ?? 'Non-Compliant',
              findings: (detail.findings ?? []).join(' '),
              connectionId: scan.connectionId ?? conn?.id ?? '',
              connectionName: name,
              totalAccounts: detail.totalAccounts ?? conn?.totalAccounts ?? 0,
              reachableAccounts: detail.reachableAccounts ?? conn?.reachableAccounts ?? 0,
            }
          })
      })
    }
  }

  const sources: SourceItem[] = [
    {
      label: 'Organizations',
      source: connectionsResult.source,
      detail:
        connectionsResult.source === 'api'
          ? 'GET /connections'
          : 'Placeholder organizations. GET /connections was not reachable.',
    },
    {
      label: 'Approved settings',
      source: settingsResult.source,
      detail:
        settingsResult.source === 'api'
          ? 'GET /settings'
          : 'Placeholder catalog, same shape as GET /settings. The API was not reachable.',
    },
    {
      label: 'Findings',
      source: findingSource,
      detail: findingDetail,
    },
    {
      label: 'Member accounts',
      source: 'mock',
      detail:
        'Shaped like ACCOUNT nodes from GET /organization/{id}. That call assumes a customer role, so it is not called from this prototype.',
    },
    {
      label: 'Drift and audit',
      source: 'mock',
      detail:
        'Shaped like GET /policy/history/{orgId} commits[] and GET /audit. Both need a signed-in tenant (and GitHub for history).',
    },
    {
      label: 'Score history',
      source: 'mock',
      detail:
        'Shaped like GET /scan-history/{id} history[] (scanId, score, timestamp, scanType). That route checks tenant ownership in DynamoDB.',
    },
  ]

  return {
    connections: connectionsResult.data,
    settings: settingsResult.data,
    findings,
    accounts: mockAccounts,
    commits: mockCommits,
    audit: mockAudit,
    history: mockHistory,
    sources,
  }
}

export function useFleetData() {
  return useQuery({
    queryKey: ['fleet-prototype'],
    queryFn: loadFleet,
  })
}

export function sourceFor(data: FleetData | undefined, label: string) {
  return data?.sources.find((item) => item.label === label)
}
