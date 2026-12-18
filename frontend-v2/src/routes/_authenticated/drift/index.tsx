import { createFileRoute } from '@tanstack/react-router'
import { DriftPage } from '@/features/fleet/drift-page'

export const Route = createFileRoute('/_authenticated/drift/')({
  component: DriftPage,
})
