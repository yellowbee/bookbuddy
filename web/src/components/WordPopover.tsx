import { useQuery } from '@tanstack/react-query'
import { Popover } from 'radix-ui'
import { api, isExplaining, type Word } from '../api'
import type { BookBuddy } from '../useBookBuddy'
import { floating } from './ui'

/** A word or phrase selected in the passage text, and where it is on screen. */
export interface Picked {
  text: string
  rect: { left: number; top: number; width: number; height: number }
}

/**
 * The selection as a word or phrase: commas go (the word commands treat them as separators), and so
 * do quotes and punctuation around it. Empty if nothing is selected or it's too long to be a phrase,
 * such as a sentence selected to copy it.
 */
export function cleanSelection(text: string): string {
  const t = text
    .replace(/,/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '')
  return t.length <= 80 && t.split(' ').length <= 6 ? t : ''
}

/** What's selected inside `within`, if it's a word or phrase. */
export function pickSelection(within: HTMLElement): Picked | null {
  const selection = window.getSelection()
  if (!selection || selection.isCollapsed || !selection.rangeCount) return null
  const range = selection.getRangeAt(0)
  if (!within.contains(range.commonAncestorContainer)) return null
  const text = cleanSelection(selection.toString())
  if (!text) return null
  const r = (range.getBoundingClientRect?.() ?? within.getBoundingClientRect()) as DOMRect
  return { text, rect: { left: r.left, top: r.top, width: r.width, height: r.height } }
}

/**
 * Under a selection: the saved entry if the passage's word list has it (in any form); otherwise
 * Save word / Cancel. Saving is for your place only, as everywhere else.
 */
export function WordPopover({
  bb,
  book,
  passage,
  picked,
  onClose,
}: {
  bb: BookBuddy
  book: number
  passage: number
  picked: Picked
  onClose: () => void
}) {
  // (under 'words', so it's fresh again once a word is saved or explained)
  const found = useQuery({
    queryKey: ['words', book, passage, 'find', picked.text],
    queryFn: () => api.findWord(book, passage, picked.text),
  })
  const { state, connected, away } = bb
  const job = state?.job ?? null
  const name = state?.name ?? 'Page'
  const { left, top, width, height } = picked.rect

  const save = () => {
    onClose()
    window.getSelection()?.removeAllRanges()
    void bb.saveWord(picked.text)
  }
  const why = away
    ? 'View only. Set this passage as current to save words.'
    : job
      ? `${name} is busy. Wait until that’s done, or stop it first.`
      : !connected
        ? 'Not connected to Book Buddy.'
        : null

  return (
    <Popover.Root open onOpenChange={(open) => !open && onClose()}>
      <Popover.Anchor asChild>
        <span aria-hidden className="pointer-events-none fixed" style={{ left, top, width, height }} />
      </Popover.Anchor>
      <Popover.Portal>
        <Popover.Content
          side="bottom"
          align="start"
          sideOffset={6}
          collisionPadding={12}
          onOpenAutoFocus={(e) => e.preventDefault()} // keep the selection where it is
          aria-label={`“${picked.text}”`}
          className={`${floating} max-w-100 text-[14px]`}
        >
          {found.error ? (
            <p className="px-4 py-3 text-danger">{found.error.message}</p>
          ) : !found.data ? (
            <p className="px-4 py-3 text-muted">Looking it up…</p>
          ) : found.data.length ? (
            <div role="tooltip" className="max-h-80 divide-y divide-border overflow-y-auto">
              {found.data.map((w) => (
                <Entry key={w.id} word={w} explaining={isExplaining(job, w.word)} />
              ))}
            </div>
          ) : (
            <div className="p-1.5">
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={!!why}
                  onClick={save}
                  className="h-9 rounded-lg px-3.5 font-medium hover:bg-accent-soft disabled:text-muted disabled:hover:bg-transparent"
                >
                  Save word
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  className="h-9 rounded-lg px-3.5 font-medium hover:bg-accent-soft"
                >
                  Cancel
                </button>
              </div>
              {why && <p className="max-w-72 px-3.5 pt-1 pb-2 text-small text-muted">{why}</p>}
            </div>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

/** A saved word as the Words tab has it: the meaning, then a conjugation if there is one. */
function Entry({ word, explaining }: { word: Word; explaining: boolean }) {
  const [meaning, ...more] = (word.notes ?? (explaining ? 'Explaining…' : 'Not explained yet.')).split('\n')
  return (
    <div className="px-4 py-3">
      <p className="font-medium">{word.word}</p>
      <p className={`mt-0.5 ${word.notes ? '' : 'text-muted'}`}>{meaning}</p>
      {more.length > 0 && <p className="mt-1.5 text-small whitespace-pre-wrap text-muted">{more.join('\n')}</p>}
    </div>
  )
}
