import { useQuery } from '@tanstack/react-query'
import { Dialog } from 'radix-ui'
import { useState } from 'react'
import { api, type Section } from '../api'
import type { BookBuddy } from '../useBookBuddy'
import { Button } from './ui'

const STATES: Record<Section['state'], string> = {
  studied: 'Studied',
  unstudied: 'Not studied yet',
  back_matter: 'Back matter',
  hidden: 'Studied',
}

/** The current book's study sections: which are studied, and where you are. Choosing one shows its
 * first passage (only to read: your place stays where it is). */
export function Sections({ bb }: { bb: BookBuddy }) {
  const book = bb.state?.book
  return (
    <Dialog.Root open={bb.sectionsOpen && !!book} onOpenChange={bb.openSections}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100vh-64px)] w-180 max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border border-border bg-raised p-6 shadow-xl"
        >
          {book && <List bb={bb} book={book.id} title={book.title} />}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

function List({ bb, book, title }: { bb: BookBuddy; book: number; title: string }) {
  const [all, setAll] = useState(false)
  const { data, error } = useQuery({
    queryKey: ['sections', book, all],
    queryFn: () => api.sections(book, all),
    staleTime: 0,
  })
  const rows = data ?? []
  const about = bb.state?.studying ? bb.state.study_about : null
  const studying = about && !about.guide && about.book_id === book ? about.section : null // being studied now
  const studied = rows.filter((r) => r.state === 'studied' || r.state === 'hidden').length
  const studyable = rows.filter((r) => r.state !== 'back_matter').length
  const hidden = rows.some((r) => r.state === 'hidden')
  const groups: { part: string; rows: Section[] }[] = []
  for (const r of rows) {
    if (!groups.length || groups.at(-1)!.part !== r.part) groups.push({ part: r.part, rows: [] })
    groups.at(-1)!.rows.push(r)
  }

  return (
    <>
      <Dialog.Title className="font-book text-dialog font-semibold">Sections</Dialog.Title>
      <p className="mt-1 text-small text-muted">
        <span className="text-ink">{title}</span>
        {data && rows.length > 0 && ` · ${studied} of ${studyable} studied`}
      </p>
      <div className="mt-4 min-h-0 flex-1 overflow-y-auto">
        {error ? (
          <p role="alert" className="text-small text-danger">
            {error.message}
          </p>
        ) : !data ? (
          <p className="text-muted">Loading…</p>
        ) : !rows.length ? (
          <p className="text-muted">This book has no file attached, so it has no sections.</p>
        ) : (
          groups.map((g, i) => (
            <section key={i} aria-label={g.part || undefined}>
              {g.part && <h3 className="mt-3 mb-1 px-3 text-small font-semibold text-muted first:mt-0">{g.part}</h3>}
              <ul className="flex flex-col gap-0.5">
                {g.rows.map((r) => (
                  <li key={r.section}>
                    <Row
                      r={r}
                      studying={r.section === studying}
                      onChoose={() => {
                        bb.view(r.start)
                        bb.openSections(false)
                      }}
                    />
                  </li>
                ))}
              </ul>
            </section>
          ))
        )}
      </div>
      <div className="mt-4 flex items-center gap-2 border-t border-border pt-4">
        {(hidden || all) && (
          <label className="flex items-center gap-2.5 text-small">
            <input type="checkbox" className="accent-accent" checked={all} onChange={(e) => setAll(e.target.checked)} />
            Show labels ahead of you
          </label>
        )}
        <span className="flex-1" />
        <Dialog.Close asChild>
          <Button kind="ghost">Close</Button>
        </Dialog.Close>
      </div>
    </>
  )
}

function Row({ r, studying, onChoose }: { r: Section; studying: boolean; onChoose: () => void }) {
  const passages = r.start === r.end ? `passage ${r.start}` : `passages ${r.start}–${r.end}`
  const label =
    r.state === 'studied' ? (r.label ?? 'Label coming') : r.state === 'hidden' ? 'Ahead of you: label hidden' : null
  return (
    <button
      type="button"
      aria-current={r.here || undefined}
      onClick={onChoose}
      title={`Show ${passages}`}
      className={`flex w-full items-baseline gap-3 rounded-lg px-3 py-2 text-left hover:bg-accent-soft ${r.here ? 'bg-accent-soft' : ''}`}
    >
      <span className="w-9 shrink-0 text-small text-muted">S{r.section}</span>
      <span className="min-w-0 flex-1">
        <span className="font-medium">{r.chapter}</span>
        {label && <span className={r.state === 'studied' && r.label ? '' : 'text-muted'}>: {label}</span>}
        <span className="block text-small text-muted">
          {passages}
          {r.discussed > 0 && ` · ${r.discussed} message${r.discussed === 1 ? '' : 's'}`}
          {r.here && <span className="text-accent"> · you are here</span>}
        </span>
      </span>
      <span className={`shrink-0 text-small ${r.state === 'unstudied' ? 'text-accent' : 'text-muted'}`}>
        {studying ? (
          <span className="font-semibold">Studying now…</span>
        ) : (
          <>
            {r.state === 'studied' || r.state === 'hidden' ? '✓ ' : ''}
            {STATES[r.state]}
          </>
        )}
      </span>
    </button>
  )
}
