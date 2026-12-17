import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'

export function formatUnix(seconds?: number | null) {
  if (!seconds) return 'Never'
  return new Date(seconds * 1000).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  })
}

export function formatIso(value?: string) {
  if (!value) return '—'
  const iso = value.includes('#') ? value.split('#')[0] : value
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

const severityClass: Record<string, string> = {
  Critical:
    'border-transparent bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200',
  High: 'border-transparent bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-200',
  Medium:
    'border-transparent bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200',
  Low: 'border-transparent bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200',
  Info: 'border-transparent bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200',
}

export function SeverityBadge({ severity }: { severity: string }) {
  return (
    <Badge variant='outline' className={cn(severityClass[severity])}>
      {severity || '—'}
    </Badge>
  )
}

export function StatusBadge({ status }: { status?: string }) {
  const ok = status === 'Compliant' || status === 'Connected' || status === 'ACTIVE' || status === 'success'
  const warn = status === 'dry_run' || status === 'SUSPENDED'
  return (
    <Badge
      variant='outline'
      className={cn(
        'border-transparent',
        ok && 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200',
        warn && 'bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200',
        !ok && !warn && 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200'
      )}
    >
      {status || '—'}
    </Badge>
  )
}
