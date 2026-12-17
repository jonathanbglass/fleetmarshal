import { type ColumnDef } from '@tanstack/react-table'
import { DataTableColumnHeader } from '@/components/data-table'
import { sourceFor, useFleetData } from './api'
import { SeverityBadge } from './format'
import { PageShell } from './page-shell'
import { ResourceTable } from './resource-table'
import type { ApprovedSetting } from './types'

const columns: ColumnDef<ApprovedSetting>[] = [
  {
    accessorKey: 'category',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Category' />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    accessorKey: 'name',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Name' />,
    cell: ({ row }) => <span className='font-medium'>{row.original.name}</span>,
  },
  {
    accessorKey: 'description',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Description' />,
    cell: ({ row }) => (
      <span className='block max-w-md text-sm text-wrap text-muted-foreground'>{row.original.description}</span>
    ),
  },
  {
    accessorKey: 'severity',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Severity' />,
    cell: ({ row }) => <SeverityBadge severity={row.original.severity} />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    accessorKey: 'reference',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Reference' />,
  },
]

export function SettingsPage() {
  const query = useFleetData()
  const data = query.data
  const rows = data?.settings ?? []
  const categories = [...new Set(rows.map((row) => row.category))]
  return (
    <PageShell
      title='Approved settings'
      description='The baseline the scanners compare each account against. Theme and layout stay in the header.'
      loading={query.isLoading}
      sources={
        data
          ? [sourceFor(data, 'Approved settings')].filter(
              (item): item is NonNullable<typeof item> => !!item
            )
          : []
      }
    >
      <ResourceTable
        data={rows}
        columns={columns}
        searchKey='name'
        searchPlaceholder='Filter settings...'
        filters={[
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
