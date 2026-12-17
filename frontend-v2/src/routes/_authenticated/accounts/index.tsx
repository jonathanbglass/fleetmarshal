import { createFileRoute } from '@tanstack/react-router'
import { AccountsPage } from '@/features/fleet/accounts-page'

export const Route = createFileRoute('/_authenticated/accounts/')({
  component: AccountsPage,
})
