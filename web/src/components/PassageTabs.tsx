import { useQuery } from '@tanstack/react-query'
import { Tabs } from 'radix-ui'
import { useState, type ReactNode } from 'react'
import { api, isExplaining } from '../api'
import type { BookBuddy } from '../useBookBuddy'

/** The height of the tab row: all that shows when the tabs are hidden. */
export const TABS_HEADER = 41

/** Words, notes and history of the viewed passage, in the lower part of the passage area, which can be
 * resized or hidden. (Adding and deleting come with Phase 3; words can already be saved by selecting
 * them in the text.) */
export function PassageTabs({
  bb,
  book,
  passage,
  open,
  onOpen,
}: {
  bb: BookBuddy
  book: number
  passage: number
  open: boolean
  onOpen: (open: boolean) => void
}) {
  const job = bb.state?.job
  const [tab, setTab] = useState('words')
  const words = useQuery({
    queryKey: ['words', book, passage],
    queryFn: () => api.words(book, passage),
  })
  const notes = useQuery({
    queryKey: ['notes', book, passage],
    queryFn: () => api.notes(book, passage),
  })
  const history = useQuery({
    queryKey: ['history', book, passage],
    queryFn: () => api.history(book, passage),
  })
  const tabs = [
    ['words', 'Words', words.data?.length],
    ['notes', 'Notes', notes.data?.length],
    ['history', 'History', history.data?.length],
  ] as const

  return (
    <Tabs.Root value={tab} onValueChange={setTab} className="flex h-full flex-col px-10">
      <div className="flex shrink-0 items-center border-b border-border" style={{ height: TABS_HEADER }}>
        <Tabs.List className="flex flex-1 gap-6" aria-label="About this passage">
          {tabs.map(([key, label, count]) => (
            <Tabs.Trigger
              key={key}
              value={key}
              onClick={() => onOpen(true)}
              className="py-2.5 text-[14px] leading-5 font-medium text-muted data-[state=active]:text-accent"
            >
              {label} {count ?? ''}
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => onOpen(!open)}
          className="py-2.5 text-small text-muted hover:text-ink"
        >
          {open ? 'Hide' : 'Show'}
        </button>
      </div>
      <div className={open ? 'min-h-0 flex-1 overflow-y-auto py-1.5' : 'hidden'}>
        <Tabs.Content value="words" tabIndex={-1}>
          <List items={words.data} empty="No words saved on this passage yet.">
            {(w) => (
              <Word
                key={w.id}
                word={w.word}
                notes={w.notes}
                explaining={!bb.away && isExplaining(job, w.word)}
                onStop={() => job && void bb.stop(job.id)}
              />
            )}
          </List>
        </Tabs.Content>
        <Tabs.Content value="notes" tabIndex={-1}>
          <List items={notes.data} empty="No notes on this passage yet.">
            {(n) => (
              <p key={n.id} className="py-2 whitespace-pre-wrap">
                {n.text}
              </p>
            )}
          </List>
        </Tabs.Content>
        <Tabs.Content value="history" tabIndex={-1}>
          <List items={history.data} empty="No discussion of this passage yet.">
            {(m) => (
              <p key={m.id} className="flex gap-3 py-2">
                <span className="font-medium">{m.role === 'user' ? 'You' : 'Page'}</span>
                <span className="min-w-0 flex-1 truncate text-small text-muted">{m.text}</span>
                <span className="text-small whitespace-nowrap text-muted">{m.ts}</span>
              </p>
            )}
          </List>
        </Tabs.Content>
      </div>
    </Tabs.Root>
  )
}

function List<T>({ items, empty, children }: { items?: T[]; empty: string; children: (item: T) => ReactNode }) {
  if (!items) return null
  return items.length ? <>{items.map(children)}</> : <p className="py-2 text-small text-muted">{empty}</p>
}

/** The first line of the notes is the meaning; more (a conjugation) opens below. */
function Word({
  word,
  notes,
  explaining,
  onStop,
}: {
  word: string
  notes: string | null
  explaining: boolean
  onStop: () => void
}) {
  const [meaning, ...more] = (notes ?? (explaining ? 'Explaining…' : 'Not explained yet')).split('\n')
  const line = (
    <>
      <span className="font-medium">{word}</span>
      <span className="ml-3 text-small text-muted">{meaning}</span>
      {!notes && explaining && (
        <button type="button" onClick={onStop} className="ml-3 text-small font-medium text-danger hover:underline">
          Stop
        </button>
      )}
    </>
  )
  if (!more.length) return <p className="py-2">{line}</p>
  return (
    <details className="py-2">
      <summary className="cursor-pointer">{line}</summary>
      <p className="mt-1 pl-4 text-small whitespace-pre-wrap text-muted">{more.join('\n')}</p>
    </details>
  )
}
