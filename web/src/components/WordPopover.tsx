import { useQuery } from '@tanstack/react-query'
import { Popover } from 'radix-ui'
import { useState } from 'react'
import { api, isExplaining, isJapanese, type NewWord, type Word } from '../api'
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

/** Japanese: the longest selection offered Save as a phrase (Save as words takes up to 80). */
export const PHRASE_MAX = 20

/**
 * Under a selection: the saved entries the passage's word list has for it (in any form; for Japanese,
 * the selection as a phrase, else each of its words); otherwise Save word / Cancel, or for Japanese,
 * Save as phrase / Save as words. Saving is for your place only, as everywhere else.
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

  const save = (word: NewWord) => {
    onClose()
    window.getSelection()?.removeAllRanges()
    void bb.saveWord(word)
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
          ) : isJapanese(picked.text) ? (
            <JapaneseSave book={book} passage={passage} text={picked.text} why={why} onSave={save} onClose={onClose} />
          ) : (
            <div className="p-1.5">
              <div className="flex items-center gap-1">
                <MenuButton disabled={!!why} onClick={() => save({ text: picked.text })}>
                  Save word
                </MenuButton>
                <MenuButton onClick={onClose}>Cancel</MenuButton>
              </div>
              {why && <Why text={why} />}
            </div>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

const MenuButton = (props: React.ComponentProps<'button'>) => (
  <button
    type="button"
    className="h-9 rounded-lg px-3.5 font-medium whitespace-nowrap hover:bg-accent-soft disabled:text-muted disabled:hover:bg-transparent"
    {...props}
  />
)

const Why = ({ text }: { text: string }) => <p className="max-w-72 px-3.5 pt-1 pb-2 text-small text-muted">{text}</p>

/**
 * Saving a Japanese selection: as one phrase (if it's short enough), or as the words checked in a
 * list of its words (japanese_processing.md, 6.2). Nothing starts checked; particles and endings are
 * dimmed; punctuation isn't listed.
 */
function JapaneseSave({
  book,
  passage,
  text,
  why,
  onSave,
  onClose,
}: {
  book: number
  passage: number
  text: string
  why: string | null
  onSave: (word: NewWord) => void
  onClose: () => void
}) {
  const [listing, setListing] = useState(false)
  const [checked, setChecked] = useState<Set<number>>(new Set())
  const pieces = useQuery({
    queryKey: ['words', book, passage, 'split', text],
    queryFn: () => api.splitWords(book, passage, text),
    enabled: listing,
  })
  const tooLong = text.length > PHRASE_MAX

  if (!listing)
    return (
      <div className="p-1.5">
        <div className="flex items-center gap-1">
          <MenuButton
            disabled={!!why || tooLong}
            title={tooLong ? `A phrase can be up to ${PHRASE_MAX} characters.` : undefined}
            onClick={() => onSave({ text, kind: 'phrase' })}
          >
            Save as phrase
          </MenuButton>
          <MenuButton disabled={!!why} onClick={() => setListing(true)}>
            Save as words
          </MenuButton>
          <MenuButton onClick={onClose}>Cancel</MenuButton>
        </div>
        {why ? <Why text={why} /> : tooLong && <Why text={`Save as phrase takes up to ${PHRASE_MAX} characters.`} />}
      </div>
    )

  const toggle = (i: number) =>
    setChecked((c) => {
      const next = new Set(c)
      if (!next.delete(i)) next.add(i)
      return next
    })
  const confirm = () =>
    onSave({
      kind: 'words',
      words: [...checked]
        .sort((a, b) => a - b)
        .map((i) => ({ word: pieces.data![i].word, form: pieces.data![i].text })),
    })
  return (
    <div className="w-80 p-1.5">
      <p className="px-2.5 pt-1.5 pb-1 text-small text-muted">Check the words to save:</p>
      {pieces.error ? (
        <p className="px-2.5 py-2 text-danger">{pieces.error.message}</p>
      ) : !pieces.data ? (
        <p className="px-2.5 py-2 text-muted">Splitting it into words…</p>
      ) : (
        <ul aria-label="Words in the selection" className="max-h-64 overflow-y-auto">
          {pieces.data.map((p, i) => (
            <li key={i}>
              <label
                className={`flex cursor-pointer items-baseline gap-2.5 rounded-lg px-2.5 py-1.5 hover:bg-accent-soft ${p.minor ? 'opacity-60' : ''}`}
              >
                <input
                  type="checkbox"
                  className="translate-y-0.5 accent-accent"
                  checked={checked.has(i)}
                  onChange={() => toggle(i)}
                />
                <span className={p.minor ? 'text-muted' : 'font-medium'}>{p.text}</span>
                <span className="min-w-0 flex-1 truncate text-small text-muted">
                  {[p.word !== p.text && p.word, p.reading && p.reading !== p.word && `(${p.reading})`]
                    .filter(Boolean)
                    .join(' ')}
                  {(p.word !== p.text || p.reading !== p.word) && ' · '}
                  {p.pos}
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-1 flex items-center justify-end gap-1 border-t border-border pt-1.5">
        <MenuButton onClick={onClose}>Cancel</MenuButton>
        <MenuButton
          disabled={!!why || !checked.size}
          onClick={confirm}
          className="h-9 rounded-lg bg-accent px-3.5 font-medium text-on-accent disabled:bg-app disabled:text-muted"
        >
          Confirm
        </MenuButton>
      </div>
      {why && <Why text={why} />}
    </div>
  )
}

/** A saved entry as the Words tab has it: the meaning, then more (the passage, other senses, a conjugation). */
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
