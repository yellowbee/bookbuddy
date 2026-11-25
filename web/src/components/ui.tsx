import type { ComponentProps } from 'react'

const kinds = {
  primary: 'bg-accent text-on-accent',
  secondary: 'bg-raised border border-border text-ink',
  ghost: 'text-ink hover:bg-accent-soft',
  away: 'bg-away text-paper',
  danger: 'bg-danger text-paper',
}

const disabled = {
  primary: 'disabled:bg-app disabled:text-muted disabled:border disabled:border-border',
  secondary: 'disabled:bg-app disabled:text-muted',
  ghost: 'disabled:text-muted disabled:opacity-70 disabled:hover:bg-transparent',
  away: 'disabled:bg-app disabled:text-muted disabled:border disabled:border-border',
  danger: 'disabled:opacity-60',
}

export function Button({
  kind = 'secondary',
  className = '',
  ...props
}: ComponentProps<'button'> & { kind?: keyof typeof kinds }) {
  return (
    <button
      type="button"
      className={`inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-lg px-3.5 text-[14px] leading-5 font-medium whitespace-nowrap disabled:cursor-default ${kinds[kind]} ${disabled[kind]} ${className}`}
      {...props}
    />
  )
}

export const floating = 'rounded-xl border border-border bg-raised shadow-lg z-50'
export const menuItem =
  'flex h-9 cursor-pointer items-center gap-2 rounded-lg px-3.5 text-[14px] font-medium outline-none select-none ' +
  'data-highlighted:bg-accent-soft data-disabled:cursor-default data-disabled:text-muted'

export function Banner({ text, action, onAction }: { text: string; action: string; onAction: () => void }) {
  return (
    <div role="alert" className="flex items-center gap-3 bg-danger-soft px-6 py-2.5 text-small text-danger">
      <span className="flex-1">{text}</span>
      <Button onClick={onAction}>{action}</Button>
    </div>
  )
}
