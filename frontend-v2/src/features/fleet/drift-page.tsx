import { type ColumnDef } from '@tanstack/react-table'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { DataTableColumnHeader } from '@/components/data-table'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { sourceFor, useFleetData } from './api'
import { StatusBadge, formatIso } from './format'
import { PageShell } from './page-shell'
import { ResourceTable } from './resource-table'
import type { AuditEntry, PolicyCommit, ScanHistoryPoint } from './types'

const commitColumns: ColumnDef<PolicyCommit>[] = [
  {
    accessorKey: 'date',
    header: ({ column }) => <DataTableColumnHeader column={column} title='When' />,
    cell: ({ row }) => formatIso(row.original.date),
  },
  {
    accessorKey: 'orgId',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Org' />,
  },
  {
    accessorKey: 'message',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Message' />,
  },
  {
    accessorKey: 'author',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Author' />,
  },
  {
    accessorKey: 'sha',
    header: ({ column }) => <DataTableColumnHeader column={column} title='SHA' />,
    cell: ({ row }) => <code className='text-xs'>{row.original.sha}</code>,
  },
]

const auditColumns: ColumnDef<AuditEntry>[] = [
  {
    accessorKey: 'createdAt',
    header: ({ column }) => <DataTableColumnHeader column={column} title='When' />,
    cell: ({ row }) => formatIso(row.original.timestamp),
  },
  {
    accessorKey: 'action',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Action' />,
  },
  {
    accessorKey: 'category',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Category' />,
    filterFn: (row, id, value: string[]) => value.includes(String(row.getValue(id) ?? '')),
  },
  {
    accessorKey: 'userEmail',
    header: ({ column }) => <DataTableColumnHeader column={column} title='User' />,
  },
  {
    accessorKey: 'result',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Result' />,
    cell: ({ row }) => <StatusBadge status={row.original.result} />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    accessorKey: 'details',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Details' />,
    cell: ({ row }) => {
      try {
        const parsed = JSON.parse(row.original.details) as { message?: string }
        return <span className='text-sm text-muted-foreground'>{parsed.message || row.original.details}</span>
      } catch {
        return <span className='text-sm text-muted-foreground'>{row.original.details}</span>
      }
    },
  },
]

function chartRows(history: ScanHistoryPoint[]) {
  const byTime = new Map<number, { label: string; platform?: number; sandbox?: number }>()
  for (const point of history) {
    const current = byTime.get(point.timestamp) ?? {
      label: new Date(point.timestamp * 1000).toLocaleDateString('en-US', {
        month: 'short',
        day: 'numeric',
      }),
    }
    if (point.connectionId.endsWith('platform')) current.platform = point.score
    if (point.connectionId.endsWith('sandbox')) current.sandbox = point.score
    byTime.set(point.timestamp, current)
  }
  return [...byTime.entries()].sort((a, b) => a[0] - b[0]).map((entry) => entry[1])
}

export function DriftPage() {
  const query = useFleetData()
  const data = query.data
  const rows = chartRows(data?.history ?? [])
  return (
    <PageShell
      title='Drift and changes'
      description='Policy commits, the audit trail, and how scores moved between scans.'
      loading={query.isLoading}
      sources={
        data
          ? [sourceFor(data, 'Drift and audit'), sourceFor(data, 'Score history')].filter(
              (item): item is NonNullable<typeof item> => !!item
            )
          : []
      }
    >
      <Card>
        <CardHeader>
          <CardTitle>Compliance over recent scans</CardTitle>
          <CardDescription>One line per placeholder organization.</CardDescription>
        </CardHeader>
        <CardContent className='h-72'>
          <ResponsiveContainer width='100%' height='100%'>
            <LineChart data={rows}>
              <CartesianGrid stroke='var(--border)' vertical={false} />
              <XAxis dataKey='label' stroke='var(--muted-foreground)' fontSize={12} tickLine={false} axisLine={false} />
              <YAxis stroke='var(--muted-foreground)' fontSize={12} tickLine={false} axisLine={false} domain={[0, 100]} />
              <Tooltip
                contentStyle={{
                  background: 'var(--popover)',
                  color: 'var(--popover-foreground)',
                  border: '1px solid var(--border)',
                  borderRadius: 8,
                }}
              />
              <Legend />
              <Line type='monotone' dataKey='platform' name='Example platform org' stroke='var(--chart-2)' strokeWidth={2} dot={false} />
              <Line type='monotone' dataKey='sandbox' name='Example sandbox org' stroke='var(--chart-1)' strokeWidth={2} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </CardContent>
      </Card>
      <section className='flex flex-col gap-3'>
        <h2 className='text-lg font-semibold tracking-tight'>Policy changes</h2>
        <ResourceTable
          data={data?.commits ?? []}
          columns={commitColumns}
          searchKey='message'
          searchPlaceholder='Filter commits...'
        />
      </section>
      <section className='flex flex-col gap-3'>
        <h2 className='text-lg font-semibold tracking-tight'>Audit trail</h2>
        <ResourceTable
          data={data?.audit ?? []}
          columns={auditColumns}
          searchKey='action'
          searchPlaceholder='Filter actions...'
          filters={[
            {
              columnId: 'category',
              title: 'Category',
              options: ['scan', 'remediation', 'connection'].map((value) => ({
                label: value,
                value,
              })),
            },
            {
              columnId: 'result',
              title: 'Result',
              options: [
                { label: 'Success', value: 'success' },
                { label: 'Dry run', value: 'dry_run' },
                { label: 'Failure', value: 'failure' },
              ],
            },
          ]}
        />
      </section>
    </PageShell>
  )
}
