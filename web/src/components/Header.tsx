import { DropdownMenu } from 'radix-ui'
import { useState } from 'react'
import type { BookBuddy } from '../useBookBuddy'
import { currentTheme, setTheme } from '../theme'
import { Button, floating, menuItem } from './ui'

const LATER = 'Not available in the browser yet'

export function Header({ bb }: { bb: BookBuddy }) {
  const { state, connected } = bb
  const [theme, show] = useState(currentTheme())
  const other = theme === 'dark' ? 'light' : 'dark'
  const job = state?.job
  const name = state?.name ?? 'Page'
  const importing = state?.importing
  const status = !connected
    ? 'Offline'
    : job?.phase === 'studying' || (!job && state?.studying)
      ? `Studying ${job?.what.split(' (')[0] ?? ''}`.trim()
      : job
        ? job.phase === 'replying'
          ? `${name} is replying`
          : job.kind === 'import'
            ? 'Saving the new book'
            : job.kind === 'word' && job.what
              ? job.what.replace(/ \d+\/\d+:/, '') // "Explaining поплёлся"
              : 'Working'
        : state?.ollama === false
          ? `${name}: unavailable`
          : `${name}: idle`
  const busy = status !== `${name}: idle` && connected && state?.ollama

  return (
    <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border bg-paper px-5">
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <Button kind="ghost" className="max-w-90 min-w-0" disabled={!connected || !!job || !state?.books.length}>
            <span className="truncate">{state?.book?.title ?? 'No book'}</span>
            <span aria-hidden className="text-[10px]">
              ▾
            </span>
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content
            align="start"
            sideOffset={4}
            className={`${floating} max-h-96 max-w-110 overflow-auto p-1.5`}
          >
            <DropdownMenu.RadioGroup value={String(state?.book?.id ?? '')}>
              {state?.books.map((b) => (
                <DropdownMenu.RadioItem
                  key={b.id}
                  value={String(b.id)}
                  className={`${menuItem} ${b.id === state.book?.id ? 'bg-accent-soft' : ''}`}
                  onSelect={() => b.id !== state.book?.id && bb.switchBook(b.id)}
                >
                  <span className="min-w-0 flex-1 truncate">{b.title}</span>
                  <span className="ml-4 text-small font-normal text-muted">{b.passages ? b.status : 'no file'}</span>
                </DropdownMenu.RadioItem>
              ))}
            </DropdownMenu.RadioGroup>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      <Button
        kind="ghost"
        disabled={!connected || !state?.book?.passages}
        title={state?.book && !state.book.passages ? 'This book has no file, so it has no sections' : undefined}
        onClick={() => bb.openSections(true)}
      >
        Sections
      </Button>
      <Button kind="ghost" disabled={!connected} onClick={() => bb.openLibrary('list')}>
        Library
      </Button>
      <Button kind="ghost" disabled title={LATER}>
        Tasks
      </Button>
      <span className="flex-1" />
      {importing && connected && (
        <span className="flex items-center gap-1 text-small text-accent">
          <span role="status" className="max-w-80 truncate">
            Importing “{importing.title}”
            {importing.step === 'indexing' && importing.total
              ? `: ${Math.round((importing.done / importing.total) * 100)}%`
              : importing.step === 'saving'
                ? ': saving'
                : '…'}
          </span>
          {importing.step !== 'saving' && (
            <Button kind="ghost" className="h-7 px-2 text-small" onClick={bb.cancelImport}>
              Cancel
            </Button>
          )}
        </span>
      )}
      <span role="status" className={`text-small whitespace-nowrap ${busy ? 'text-accent' : 'text-muted'}`}>
        {status}
      </span>
      <Button disabled title={LATER}>
        Study book
      </Button>
      <Button kind="ghost" disabled title={LATER}>
        Help
      </Button>
      <Button
        kind="ghost"
        aria-label={`Use the ${other} theme`}
        onClick={() => {
          setTheme(other)
          show(other)
        }}
      >
        {other === 'dark' ? 'Dark' : 'Light'}
      </Button>
    </header>
  )
}
