import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { sourceFor, useFleetData } from './api'
import { SeverityBadge, StatusBadge, formatUnix } from './format'
import { PageShell } from './page-shell'

export function DashboardPage() {
  const query = useFleetData()
  const data = query.data
  const connections = data?.connections ?? []
  const scanned = connections.filter((conn) => conn.complianceScore !== undefined)
  const avg = scanned.length
    ? Math.round(
        scanned.reduce((sum, conn) => sum + (conn.complianceScore ?? 0), 0) / scanned.length
      )
    : null
  const accounts = connections.reduce((sum, conn) => sum + (conn.totalAccounts ?? 0), 0)
  const severityRank: Record<string, number> = { Critical: 0, High: 1, Medium: 2, Low: 3, Info: 4 }
  const open = (data?.findings ?? [])
    .filter((row) => row.status !== 'Compliant')
    .sort((a, b) => (severityRank[a.severity] ?? 9) - (severityRank[b.severity] ?? 9))
  const bySeverity = ['Critical', 'High', 'Medium', 'Low'].map((severity) => ({
    severity,
    count: open.filter((row) => row.severity === severity).length,
  }))
  const byOrg = connections.map((conn) => ({
    name: conn.name
      .replace(/^Example /, '')
      .replace(/ org$/, '')
      .replace(/\b\w/g, (letter) => letter.toUpperCase()),
    score: conn.complianceScore ?? 0,
  }))

  return (
    <PageShell
      title='Overview'
      description='Compliance across connected organizations.'
      loading={query.isLoading}
      sources={
        data
          ? [sourceFor(data, 'Organizations'), sourceFor(data, 'Findings')].filter(
              (item): item is NonNullable<typeof item> => !!item
            )
          : []
      }
    >
      <div className='grid gap-4 sm:grid-cols-2 lg:grid-cols-4'>
        <Metric label='Organizations' value={String(connections.length)} hint='Connections on this tenant' />
        <Metric
          label='Average score'
          value={avg === null ? '—' : `${avg}`}
          hint={scanned.length ? `${scanned.length} scanned` : 'No completed scan'}
        />
        <Metric label='Accounts' value={String(accounts)} hint='Reported by the last scan' />
        <Metric label='Open findings' value={String(open.length)} hint='Non-compliant controls' />
      </div>

      <div className='grid gap-4 lg:grid-cols-7'>
        <Card className='lg:col-span-4'>
          <CardHeader>
            <CardTitle>Compliance by organization</CardTitle>
            <CardDescription>Latest score on each connection. Unscanned orgs show 0.</CardDescription>
          </CardHeader>
          <CardContent className='h-72 ps-0'>
            <ResponsiveContainer width='100%' height='100%'>
              <BarChart data={byOrg}>
                <CartesianGrid stroke='var(--border)' vertical={false} />
                <XAxis dataKey='name' stroke='var(--muted-foreground)' fontSize={12} tickLine={false} axisLine={false} />
                <YAxis stroke='var(--muted-foreground)' fontSize={12} tickLine={false} axisLine={false} domain={[0, 100]} />
                <Tooltip
                  cursor={{ fill: 'var(--muted)' }}
                  contentStyle={{ background: 'var(--popover)', color: 'var(--popover-foreground)', border: '1px solid var(--border)', borderRadius: 8 }}
                />
                <Bar dataKey='score' fill='var(--chart-2)' radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
        <Card className='lg:col-span-3'>
          <CardHeader>
            <CardTitle>Open findings by severity</CardTitle>
            <CardDescription>Counts from the findings table.</CardDescription>
          </CardHeader>
          <CardContent className='h-72 ps-0'>
            <ResponsiveContainer width='100%' height='100%'>
              <BarChart data={bySeverity}>
                <CartesianGrid stroke='var(--border)' vertical={false} />
                <XAxis dataKey='severity' stroke='var(--muted-foreground)' fontSize={12} tickLine={false} axisLine={false} />
                <YAxis stroke='var(--muted-foreground)' fontSize={12} tickLine={false} axisLine={false} allowDecimals={false} />
                <Tooltip
                  cursor={{ fill: 'var(--muted)' }}
                  contentStyle={{ background: 'var(--popover)', color: 'var(--popover-foreground)', border: '1px solid var(--border)', borderRadius: 8 }}
                />
                <Bar dataKey='count' fill='var(--chart-1)' radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Organizations</CardTitle>
          <CardDescription>Same records as the accounts page.</CardDescription>
        </CardHeader>
        <CardContent className='grid gap-3'>
          {connections.map((conn) => (
            <div key={conn.id} className='flex flex-wrap items-center justify-between gap-3 rounded-lg border px-3 py-3'>
              <div>
                <p className='font-medium'>{conn.name}</p>
                <p className='text-sm text-muted-foreground'>
                  {conn.orgId || 'No organization id'} · last scan {formatUnix(conn.lastScan)}
                </p>
              </div>
              <div className='flex items-center gap-2'>
                <StatusBadge status={conn.status} />
                <span className='text-sm font-medium tabular-nums'>
                  {conn.complianceScore === undefined ? 'Not scanned' : `${conn.complianceScore}`}
                </span>
              </div>
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Highest severity open findings</CardTitle>
        </CardHeader>
        <CardContent className='grid gap-3'>
          {open.slice(0, 5).map((row) => (
            <div key={row.id} className='flex flex-wrap items-start justify-between gap-3'>
              <div>
                <p className='font-medium'>{row.name}</p>
                <p className='text-sm text-muted-foreground'>
                  {row.connectionName}
                  {row.findings ? ` · ${row.findings}` : ''}
                </p>
              </div>
              <SeverityBadge severity={row.severity} />
            </div>
          ))}
          {open.length === 0 ? (
            <p className='text-sm text-muted-foreground'>No open findings.</p>
          ) : null}
        </CardContent>
      </Card>
    </PageShell>
  )
}

function Metric({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <Card>
      <CardHeader className='pb-2'>
        <CardDescription>{label}</CardDescription>
        <CardTitle className='text-3xl font-semibold tabular-nums'>{value}</CardTitle>
      </CardHeader>
      <CardContent>
        <p className='text-xs text-muted-foreground'>{hint}</p>
      </CardContent>
    </Card>
  )
}
