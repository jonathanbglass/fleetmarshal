import { createFileRoute } from '@tanstack/react-router'
import { DashboardPage } from '@/features/fleet/dashboard'

export const Route = createFileRoute('/_authenticated/')({
  component: DashboardPage,
})
