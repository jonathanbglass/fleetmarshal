import { ConfigDrawer } from '@/components/config-drawer'
import { Header } from '@/components/layout/header'
import { Main } from '@/components/layout/main'
import { ProfileDropdown } from '@/components/profile-dropdown'
import { Search } from '@/components/search'
import { ThemeSwitch } from '@/components/theme-switch'
import { Skeleton } from '@/components/ui/skeleton'
import { SourceNote } from './source-note'
import type { SourceItem } from './types'

export function PageShell({
  title,
  description,
  sources,
  loading,
  children,
}: {
  title: string
  description: string
  sources?: SourceItem[]
  loading?: boolean
  children: React.ReactNode
}) {
  return (
    <>
      <Header>
        <Search className='me-auto' placeholder='Search pages' />
        <ThemeSwitch />
        <ConfigDrawer />
        <ProfileDropdown />
      </Header>
      <Main className='flex flex-1 flex-col gap-4 sm:gap-6'>
        <div>
          <h1 className='text-2xl font-bold tracking-tight'>{title}</h1>
          <p className='text-muted-foreground'>{description}</p>
        </div>
        {loading ? (
          <div className='grid gap-4 sm:grid-cols-2 lg:grid-cols-4'>
            <Skeleton className='h-28' />
            <Skeleton className='h-28' />
            <Skeleton className='h-28' />
            <Skeleton className='h-28' />
          </div>
        ) : (
          <>
            {sources ? <SourceNote items={sources} /> : null}
            {children}
          </>
        )}
      </Main>
    </>
  )
}
