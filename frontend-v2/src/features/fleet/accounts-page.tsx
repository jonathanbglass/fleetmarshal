import { type ColumnDef } from '@tanstack/react-table'
import { DataTableColumnHeader } from '@/components/data-table'
import { sourceFor, useFleetData } from './api'
import { StatusBadge, formatUnix } from './format'
import { PageShell } from './page-shell'
import { ResourceTable } from './resource-table'
import type { Connection, OrgAccount } from './types'

const orgColumns: ColumnDef<Connection>[] = [
  {
    accessorKey: 'name',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Organization' />,
  },
  {
    accessorKey: 'orgId',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Org id' />,
    cell: ({ row }) => row.original.orgId || '—',
  },
  {
    accessorKey: 'status',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Status' />,
    cell: ({ row }) => <StatusBadge status={row.original.status} />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    accessorKey: 'complianceScore',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Score' />,
    cell: ({ row }) =>
      row.original.complianceScore === undefined ? 'Not scanned' : row.original.complianceScore,
  },
  {
    accessorKey: 'totalAccounts',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Accounts' />,
    cell: ({ row }) => row.original.totalAccounts ?? '—',
  },
  {
    accessorKey: 'reachableAccounts',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Reachable' />,
    cell: ({ row }) => row.original.reachableAccounts ?? '—',
  },
  {
    id: 'controlTower',
    accessorFn: (row) => (row.isControlTower ? 'Yes' : 'No'),
    header: ({ column }) => <DataTableColumnHeader column={column} title='Control Tower' />,
  },
  {
    accessorKey: 'lastScan',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Last scan' />,
    cell: ({ row }) => formatUnix(row.original.lastScan),
  },
]

const accountColumns: ColumnDef<OrgAccount>[] = [
  {
    accessorKey: 'name',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Account' />,
  },
  {
    accessorKey: 'id',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Account id' />,
  },
  {
    accessorKey: 'organizationName',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Organization' />,
  },
  {
    accessorKey: 'parentName',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Parent' />,
    cell: ({ row }) => (
      <span>
        {row.original.parentName}
        <span className='ms-2 text-muted-foreground'>{row.original.parentId}</span>
      </span>
    ),
  },
  {
    accessorKey: 'email',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Email' />,
  },
  {
    accessorKey: 'status',
    header: ({ column }) => <DataTableColumnHeader column={column} title='Status' />,
    cell: ({ row }) => <StatusBadge status={row.original.status} />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
  {
    id: 'reachable',
    accessorFn: (row) => (row.reachable ? 'Yes' : 'No'),
    header: ({ column }) => <DataTableColumnHeader column={column} title='Reachable' />,
    filterFn: (row, id, value: string[]) => value.includes(row.getValue(id)),
  },
]

export function AccountsPage() {
  const query = useFleetData()
  const data = query.data
  return (
    <PageShell
      title='Accounts'
      description='Organizations you connect, and the member accounts inside them.'
      loading={query.isLoading}
      sources={
        data
          ? [sourceFor(data, 'Organizations'), sourceFor(data, 'Member accounts')].filter(
              (item): item is NonNullable<typeof item> => !!item
            )
          : []
      }
    >
      <section className='flex flex-col gap-3'>
        <h2 className='text-lg font-semibold tracking-tight'>Organizations</h2>
        <ResourceTable
          data={data?.connections ?? []}
          columns={orgColumns}
          searchKey='name'
          searchPlaceholder='Filter organizations...'
          filters={[
            {
              columnId: 'status',
              title: 'Status',
              options: [
                { label: 'Connected', value: 'Connected' },
                { label: 'Error', value: 'Error' },
              ],
            },
          ]}
        />
      </section>
      <section className='flex flex-col gap-3'>
        <h2 className='text-lg font-semibold tracking-tight'>Member accounts</h2>
        <ResourceTable
          data={data?.accounts ?? []}
          columns={accountColumns}
          searchKey='name'
          searchPlaceholder='Filter accounts...'
          filters={[
            {
              columnId: 'status',
              title: 'Status',
              options: [
                { label: 'Active', value: 'ACTIVE' },
                { label: 'Suspended', value: 'SUSPENDED' },
              ],
            },
            {
              columnId: 'reachable',
              title: 'Reachable',
              options: [
                { label: 'Yes', value: 'Yes' },
                { label: 'No', value: 'No' },
              ],
            },
          ]}
        />
      </section>
    </PageShell>
  )
}
