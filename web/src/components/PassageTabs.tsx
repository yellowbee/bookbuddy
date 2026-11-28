import { useQuery } from '@tanstack/react-query'
import { Tabs } from 'radix-ui'
import { useState, type ReactNode } from 'react'
import { api, isExplaining, type Note } from '../api'
import type { BookBuddy } from '../useBookBuddy'
import { Button } from './ui'

/** The height of the tab row: all that shows when the tabs are hidden. */
export const TABS_HEADER = 41

/** Words, notes and history of the viewed passage, in the lower part of the passage area, which can be
 * resized or hidden. On your current passage, words (saved by selecting them in the text) and notes
 * can be deleted here, and notes added. (Deleting messages comes with Phase 3.) */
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
          {bb.away && !!words.data?.length && (
            <p className="py-2 text-small text-away">View only. Set this passage as current to add or delete.</p>
          )}
          <List items={words.data} empty="No words saved on this passage yet.">
            {(w) => (
              <Word
                key={w.id}
                word={w.word}
                notes={w.notes}
                explaining={!bb.away && isExplaining(job, w.word)}
                onStop={() => job && void bb.stop(job.id)}
                onDelete={bb.away || !bb.connected ? undefined : () => bb.deleteWord(w.id)}
              />
            )}
          </List>
        </Tabs.Content>
        <Tabs.Content value="notes" tabIndex={-1}>
          {bb.away ? (
            !!notes.data?.length && (
              <p className="py-2 text-small text-away">View only. Set this passage as current to add or delete.</p>
            )
          ) : (
            <NewNote key={`${book}/${passage}`} disabled={!bb.connected} onAdd={bb.addNote} />
          )}
          <List items={notes.data} empty="No notes on this passage yet.">
            {(n) => (
              <NoteRow key={n.id} note={n} onDelete={bb.away || !bb.connected ? undefined : () => bb.deleteNote(n.id)} />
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
  onDelete,
}: {
  word: string
  notes: string | null
  explaining: boolean
  onStop: () => void
  onDelete?: () => Promise<boolean> // none when viewing another passage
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
  const entry = !more.length ? (
    <p className="py-2">{line}</p>
  ) : (
    <details className="py-2">
      <summary className="cursor-pointer">{line}</summary>
      <p className="mt-1 pl-4 text-small whitespace-pre-wrap text-muted">{more.join('\n')}</p>
    </details>
  )
  return (
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1">{entry}</div>
      {onDelete && <Delete what={word} onDelete={onDelete} />}
    </div>
  )
}

/** The field for a new note on the current passage. Add note, or Ctrl+Enter, saves it; Enter is a
 * new line, since a note can have several. */
function NewNote({ disabled, onAdd }: { disabled: boolean; onAdd: (text: string) => Promise<boolean> }) {
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const empty = !draft.trim()
  const add = async () => {
    if (empty || busy || disabled) return
    setBusy(true)
    if (await onAdd(draft)) setDraft('')
    setBusy(false)
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        void add()
      }}
      className="mt-1.5 mb-1 flex items-end gap-3 rounded-lg border border-border bg-raised py-2 pr-2 pl-3.5 focus-within:border-accent"
    >
      <textarea
        rows={2}
        value={draft}
        aria-label="New note"
        placeholder="Write a note on this passage…"
        disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) {
            e.preventDefault()
            void add()
          }
        }}
        className="field-sizing-content max-h-40 min-h-11 flex-1 resize-none bg-transparent py-0.5 outline-none placeholder:text-muted"
      />
      <Button type="submit" kind="primary" disabled={empty || busy || disabled} title="Add note (Ctrl+Enter)">
        Add note
      </Button>
    </form>
  )
}

/** "2026-11-27 14:05" as "Nov 27" (with the year if it isn't this year); the full time on hover. */
export function noteDate(added: string, today = new Date()): string {
  const d = new Date(added.replace(' ', 'T'))
  if (Number.isNaN(d.getTime())) return added
  const year = d.getFullYear() === today.getFullYear() ? undefined : 'numeric'
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year })
}

const clip = (text: string) => (text.length > 30 ? `${text.slice(0, 30).trimEnd()}…` : text)

function NoteRow({ note, onDelete }: { note: Note; onDelete?: () => Promise<boolean> }) {
  return (
    <div className="flex items-start gap-3">
      <p className="min-w-0 flex-1 py-2 whitespace-pre-wrap">{note.text}</p>
      {note.added && (
        <span title={note.added} className="py-2 text-small whitespace-nowrap text-muted">
          {noteDate(note.added)}
        </span>
      )}
      {onDelete && <Delete what={`note “${clip(note.text)}”`} onDelete={onDelete} />}
    </div>
  )
}

/** Delete, which asks first ("Delete? Yes / No"): a stray click is easy. */
function Delete({ what, onDelete }: { what: string; onDelete: () => Promise<boolean> }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const small = 'text-small font-medium hover:underline disabled:opacity-50'
  if (!asking)
    return (
      <button
        type="button"
        aria-label={`Delete ${what}`}
        onClick={() => setAsking(true)}
        className={`py-2 text-muted hover:text-danger ${small}`}
      >
        Delete
      </button>
    )
  return (
    <span
      role="group"
      aria-label={`Delete ${what}?`}
      onKeyDown={(e) => e.key === 'Escape' && setAsking(false)}
      className="flex shrink-0 items-center gap-2 py-2 text-small"
    >
      <span className="text-danger">Delete?</span>
      <button
        type="button"
        autoFocus
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          if (!(await onDelete())) {
            setBusy(false)
            setAsking(false)
          }
        }}
        className={`text-danger ${small}`}
      >
        Yes
      </button>
      <button type="button" disabled={busy} onClick={() => setAsking(false)} className={`text-muted ${small}`}>
        No
      </button>
    </span>
  )
}
