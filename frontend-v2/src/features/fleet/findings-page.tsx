import { type ColumnDef } from '@tanstack/react-table'
import { DataTableColumnHeader } from '@/components/data-table'
import { sourceFor, useFleetData } from './api'
import { SeverityBadge, StatusBadge } from './format'
import { PageShell } from './page-shell'
import { ResourceTable } from './resource-table'
import type { FindingRow } from './types'

const columns: ColumnDef<FindingRow>[] = [
  {
    accessorKey: 'name',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Control' />,
    cell: ({ row }) => (
      <div>
        <p className='font-medium'>{row.original.name}</p>
        <p className='max-w-md text-xs text-muted-foreground'>{row.original.description}</p>
      </div>
    ),
  },
  {
    accessorKey: 'category',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Category' />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    accessorKey: 'severity',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Severity' />,
    cell: ({ row }) => <SeverityBadge severity={row.original.severity} />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    accessorKey: 'status',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Status' />,
    cell: ({ row }) => <StatusBadge status={row.original.status} />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    accessorKey: 'connectionName',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Organization' />,
    cell: ({ row }) => <span className='whitespace-nowrap'>{row.original.connectionName}</span>,
  },
  {
    accessorKey: 'findings',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Detail' />,
    cell: ({ row }) => (
      <span className='text-sm text-muted-foreground'>{row.original.findings || '—'}</span>
    ),
  },
]

export function FindingsPage() {
  const query = useFleetData()
  const data = query.data
  const rows = data?.findings ?? []
  const categories = [...new Set(rows.map((row) => row.category).filter(Boolean))]
  return (
    <PageShell
      title='Findings'
      description='Each approved setting, and whether the latest scan passed it.'
      loading={query.isLoading}
      sources={
        data
          ? [sourceFor(data, 'Findings'), sourceFor(data, 'Approved settings')].filter(
              (item): item is NonNullable<typeof item> => !!item
            )
          : []
      }
    >
      <ResourceTable
        data={rows}
        columns={columns}
        searchKey='name'
        searchPlaceholder='Filter controls...'
        filters={[
          {
            columnId: 'status',
            title: 'Status',
            options: [
              { label: 'Non-compliant', value: 'Non-Compliant' },
              { label: 'Compliant', value: 'Compliant' },
            ],
          },
          {
            columnId: 'severity',
            title: 'Severity',
            options: ['Critical', 'High', 'Medium', 'Low', 'Info'].map((value) => ({
              label: value,
              value,
            })),
          },
          {
            columnId: 'category',
            title: 'Category',
            options: categories.map((value) => ({ label: value, value })),
          },
        ]}
      />
    </PageShell>
  )
}
