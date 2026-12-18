import { toast } from 'sonner'
import { ConfirmDialog } from '@/components/confirm-dialog'

interface SignOutDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function SignOutDialog({ open, onOpenChange }: SignOutDialogProps) {
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title='Sign out'
      desc='This prototype does not sign in to Cognito. Closing this dialog leaves you on the preview.'
      confirmText='Close'
      handleConfirm={() => {
        toast.message('Sign-in is not wired in this prototype.')
        onOpenChange(false)
      }}
      className='sm:max-w-sm'
    />
  )
}
