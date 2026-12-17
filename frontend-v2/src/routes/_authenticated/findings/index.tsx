import { createFileRoute } from '@tanstack/react-router'
import { FindingsPage } from '@/features/fleet/findings-page'

export const Route = createFileRoute('/_authenticated/findings/')({
  component: FindingsPage,
})
