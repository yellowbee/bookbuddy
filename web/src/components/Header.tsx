import { DropdownMenu } from 'radix-ui'
import { useEffect, useState } from 'react'
import type { BookBuddy } from '../useBookBuddy'
import { currentTheme, setTheme } from '../theme'
import { Button, floating, menuItem } from './ui'

const LATER = 'Not available in the browser yet'

/** "Studying section 5/56 · Глава 3", with the book's title if it isn't the current one; null if
 * the server hasn't said what is being studied. */
function studyStatus({ state }: BookBuddy) {
  const about = state?.studying ? state.study_about : null
  if (!about) return null
  const book = state?.books.find((b) => b.id === about.book_id)
  const of = about.book_id !== state?.book?.id && book ? ` of “${book.title}”` : ''
  if (about.guide) return `Writing the reader’s guide${of ? ` for “${book!.title}”` : ''}`
  return `Studying section ${about.section}${book?.sections ? `/${book.sections}` : ''}${of} · ${about.chapter}`
}

/** Dots that run while something is being studied: ".", "..", "...". In a slot as wide as "...", so
 * the status beside them doesn't move. A steady "…" if the system asks for less motion. */
function RunningDots() {
  const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  const [n, setN] = useState(1)
  useEffect(() => {
    if (still) return
    const timer = setInterval(() => setN((k) => (k % 3) + 1), 500)
    return () => clearInterval(timer)
  }, [still])
  return (
    <span aria-hidden className="inline-block w-[3ch] shrink-0 text-left">
      {still ? '…' : '.'.repeat(n)}
    </span>
  )
}

export function Header({ bb }: { bb: BookBuddy }) {
  const { state, connected } = bb
  const [theme, show] = useState(currentTheme())
  const other = theme === 'dark' ? 'light' : 'dark'
  const job = state?.job
  const name = state?.name ?? 'Page'
  const importing = state?.importing
  const session = state?.session ?? null // the book a study session is studying
  const studying = connected && (job?.phase === 'studying' || (!job && !!state?.studying))
  const status = !connected
    ? 'Offline'
    : studying
      ? studyStatus(bb) ?? `Studying ${job?.what.split(' (')[0] ?? ''}`.trim()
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
      <span role="status" title={status} className={`flex max-w-110 text-small ${busy ? 'text-accent' : 'text-muted'}`}>
        <span className="truncate">{status}</span>
        {studying && <RunningDots />}
      </span>
      {session !== null ? (
        <Button
          disabled={!connected}
          title={`Stop studying “${state?.books.find((b) => b.id === session)?.title ?? 'the book'}”`}
          onClick={() => bb.study(false)}
        >
          Stop study
        </Button>
      ) : (
        <Button
          disabled={!connected || !state?.book?.passages || state.book.fully_studied || state.ollama === false}
          title={
            state?.book && !state.book.passages
              ? 'This book has no file, so there’s nothing to study'
              : state?.book?.fully_studied
                ? 'This book is fully studied'
                : `Study the whole book now, section after section, until it’s done. Typing a message stops it.`
          }
          onClick={() => bb.study(true)}
        >
          Study book
        </Button>
      )}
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
