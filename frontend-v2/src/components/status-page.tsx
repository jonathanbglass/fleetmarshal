import { useNavigate, useRouter } from '@tanstack/react-router'
import { Button } from '@/components/ui/button'

export function NotFoundError() {
  const navigate = useNavigate()
  const { history } = useRouter()
  return (
    <div className='h-svh'>
      <div className='m-auto flex h-full w-full flex-col items-center justify-center gap-2'>
        <h1 className='text-[7rem] leading-tight font-bold'>404</h1>
        <span className='font-medium'>Page not found</span>
        <p className='text-center text-muted-foreground'>
          That route is not part of this prototype.
        </p>
        <div className='mt-6 flex gap-4'>
          <Button variant='outline' onClick={() => history.go(-1)}>
            Go back
          </Button>
          <Button onClick={() => navigate({ to: '/' })}>Dashboard</Button>
        </div>
      </div>
    </div>
  )
}

export function GeneralError() {
  const navigate = useNavigate()
  return (
    <div className='h-svh'>
      <div className='m-auto flex h-full w-full flex-col items-center justify-center gap-2'>
        <h1 className='text-[7rem] leading-tight font-bold'>500</h1>
        <span className='font-medium'>Something went wrong</span>
        <div className='mt-6'>
          <Button onClick={() => navigate({ to: '/' })}>Dashboard</Button>
        </div>
      </div>
    </div>
  )
}
