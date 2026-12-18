import { Badge } from '@/components/ui/badge'
import type { SourceItem } from './types'

export function SourceNote({ items }: { items: SourceItem[] }) {
  if (!items.length) return null
  return (
    <div className='flex flex-col gap-2 rounded-lg border bg-muted/40 px-3 py-2'>
      {items.map((item) => (
        <div key={item.label} className='flex flex-wrap items-start gap-2 text-sm'>
          <Badge variant={item.source === 'api' ? 'default' : 'secondary'}>
            {item.source === 'api' ? 'Live API' : 'Mock data'}
          </Badge>
          <span className='font-medium'>{item.label}.</span>
          <span className='text-muted-foreground'>{item.detail}</span>
        </div>
      ))}
    </div>
  )
}
