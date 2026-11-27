import { useQuery } from '@tanstack/react-query'
import { DropdownMenu, Popover } from 'radix-ui'
import { useEffect, useRef, useState } from 'react'
import { Group, Panel, Separator, useDefaultLayout, usePanelRef } from 'react-resizable-panels'
import { api, type Passage } from '../api'
import type { BookBuddy } from '../useBookBuddy'
import { PassageSearch } from './PassageSearch'
import { PassageTabs, TABS_HEADER } from './PassageTabs'
import { pickSelection, WordPopover, type Picked } from './WordPopover'
import { Button, floating, menuItem } from './ui'

const usePassage = (book: number | null, n: number | null) =>
  useQuery({
    queryKey: ['passage', book, n],
    queryFn: () => api.passage(book!, n!),
    enabled: book !== null && n !== null,
    staleTime: 60_000,
  })

export function PassageArea({ bb }: { bb: BookBuddy }) {
  const { state, viewed, away } = bb
  const book = state?.book ?? null
  const bookId = book?.id ?? null
  const { data: passage, error } = usePassage(bookId, viewed)
  const scroller = useRef<HTMLDivElement>(null)
  const textBox = useRef<HTMLDivElement>(null)
  const [picked, setPicked] = useState<Picked | null>(null)
  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 0
    setPicked(null)
  }, [bookId, viewed])
  // After the mouse or Shift+arrows: the browser has settled the selection by the next tick.
  const pick = () => setTimeout(() => setPicked(textBox.current && pickSelection(textBox.current)))
  const split = useDefaultLayout({
    id: 'passage-split',
    storage: localStorage,
  })
  const tabsPanel = usePanelRef()
  const [tabsOpen, setTabsOpen] = useState(true)

  if (!state) return null
  if (!book) return <NoBook bb={bb} />
  if (viewed === null) return <NoFile title={book.title} progress={book.progress} name={state.name} />

  const locked = !bb.connected || !!state.job
  return (
    <section aria-label="Passage" className="h-full bg-paper">
      <Group orientation="vertical" className="h-full" {...split}>
        <Panel id="reading" minSize={200} className="flex h-full min-h-0 flex-col">
          {away && (
            <div className="flex items-center gap-2 bg-away-soft px-4 py-2.5 pl-10 text-away">
              <span role="status" className="flex-1 text-[14px] font-medium">
                Viewing passage {viewed}. Your place is {state.passage}.
                {bb.replyReady && ` ${state.name}’s reply is ready there.`}
              </span>
              <Button onClick={bb.returnToPlace}>Return to {state.passage}</Button>
              <Button kind="away" disabled={locked} onClick={() => bb.setCurrent(viewed)}>
                Set current
              </Button>
            </div>
          )}
          <div
            ref={scroller}
            className="min-h-0 flex-1 overflow-y-auto px-10 py-6.5"
            tabIndex={0}
            aria-label="Passage text"
            onMouseUp={pick}
            onKeyUp={(e) => e.shiftKey && pick()}
            onScroll={() => setPicked(null)}
          >
            {error && <p className="text-danger">{error.message}</p>}
            {passage && (
              <>
                <Heading passage={passage} here={!away} />
                {bb.run.slice(0, -1).map((n) => (
                  <Earlier key={n} book={book.id} n={n} />
                ))}
                {bb.run.length > 1 && <PassageMark n={passage.passage} />}
                <div ref={textBox}>
                  <Text text={passage.text} />
                </div>
              </>
            )}
          </div>
          {picked && passage && (
            <WordPopover
              bb={bb}
              book={book.id}
              passage={passage.passage}
              picked={picked}
              onClose={() => setPicked(null)}
            />
          )}
          <Controls bb={bb} total={passage?.total ?? book.passages} locked={locked} />
        </Panel>
        <Separator
          aria-label="Resize the passage and its tabs"
          className="h-px bg-border outline-offset-0 hover:bg-accent data-[separator=active]:bg-accent"
        />
        <Panel
          id="tabs"
          panelRef={tabsPanel}
          defaultSize={185}
          minSize={90}
          collapsible
          collapsedSize={TABS_HEADER}
          onResize={(size) => {
            const open = !tabsPanel.current?.isCollapsed()
            setTabsOpen(open)
            if (open) localStorage.setItem('tabs-height', String(Math.round(size.inPixels)))
          }}
          className="h-full"
        >
          <PassageTabs
            bb={bb}
            book={book.id}
            passage={viewed}
            open={tabsOpen}
            onOpen={(open) => {
              const panel = tabsPanel.current
              if (!open) return panel?.collapse()
              // (after a reload the panel no longer knows the height they had: it's remembered here)
              const height = Number(localStorage.getItem('tabs-height'))
              if (height) panel?.resize(height)
              else panel?.expand()
            }}
          />
        </Panel>
      </Group>
    </section>
  )
}

/** The chapter as the title shows it. A scene number under a chapter ("第一章 › ５", as in 白夜行)
 * gives way to the study section's number, as the Sections list numbers it: "第一章 › S7". */
export function chapterTitle(chapter: string, section: number | null) {
  if (chapter === 'Opening') return '' // text before the first chapter
  const levels = chapter.split(' › ')
  if (levels.length > 1 && section !== null && /^[0-9０-９]{1,4}$/.test(levels.at(-1)!))
    return [...levels.slice(0, -1), `S${section}`].join(' › ')
  return chapter
}

function Heading({ passage: p, here }: { passage: Passage; here: boolean }) {
  const chapter = chapterTitle(p.chapter, p.section)
  return (
    <div className="mb-4">
      {/* The chapter, then the section's label once it's studied. Text before the first chapter
          ("Opening") has no chapter title: the label alone is the title. */}
      {chapter && <h1 className="font-book text-title font-semibold">{chapter}</h1>}
      {p.label &&
        (chapter ? (
          <h2 className="mt-0.5 font-book text-dialog text-ink/80">{p.label}</h2>
        ) : (
          <h1 className="font-book text-title font-semibold">{p.label}</h1>
        ))}
      {!chapter && !p.label && <h1 className="font-book text-title font-semibold">{p.chapter}</h1>}
      <p className="mt-1 flex items-center gap-3 text-small text-muted">
        <span>
          {p.section !== null && `Section ${p.section}/${p.sections}  ·  `}
          Passage {p.passage}/{p.total}
        </span>
        {here && (
          <span className="rounded-full bg-accent-soft px-3 py-0.5 text-label font-semibold text-accent">
            Your place
          </span>
        )}
      </p>
    </div>
  )
}

function Text({ text }: { text: string }) {
  return (
    <div className="max-w-160 space-y-3 font-book text-passage">
      {text.split(/\n\s*\n/).map((para, i) => (
        <p key={i}>{para}</p>
      ))}
    </div>
  )
}

const PassageMark = ({ n }: { n: number }) => (
  <p className="mt-8 mb-2 text-label font-semibold text-muted">Passage {n}</p>
)

/** A passage above the current one, when Next showed several. */
function Earlier({ book, n }: { book: number; n: number }) {
  const { data } = usePassage(book, n)
  return (
    <>
      <PassageMark n={n} />
      {data && <Text text={data.text} />}
    </>
  )
}

function Controls({ bb, total, locked }: { bb: BookBuddy; total: number; locked: boolean }) {
  const { state, viewed, connected } = bb
  const book = state!.book!
  const label = book.next === null ? 'End of book' : book.started ? 'Next passage' : 'Start reading'
  const cannotNext = locked || book.next === null
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 px-10 py-3">
      <Button disabled={!connected || viewed! <= 1} onClick={() => bb.view(viewed! - 1)}>
        <span aria-hidden>←</span> Back
      </Button>
      <Button disabled={!connected || viewed! >= total} onClick={() => bb.view(viewed! + 1)}>
        Forward <span aria-hidden>→</span>
      </Button>
      <GoTo total={total} disabled={!connected} onGo={bb.view} />
      <PassageSearch key={book.id} book={book.id} place={state!.passage} disabled={!connected} onView={bb.view} />
      <span className="flex-1" />
      <div className="flex">
        <Button kind="primary" className="rounded-r-none pr-2" disabled={cannotNext} onClick={() => bb.next(1, true)}>
          {label}
        </Button>
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <Button
              kind="primary"
              className="rounded-l-none pr-3 pl-1.5"
              disabled={cannotNext}
              aria-label="More ways to read on"
            >
              <span aria-hidden className="text-[10px]">
                ▾
              </span>
            </Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content align="end" side="top" sideOffset={6} className={`${floating} min-w-52 p-1.5`}>
              {[1, 2, 3].map((n) => (
                <DropdownMenu.Item key={n} className={menuItem} onSelect={() => bb.next(n, true)}>
                  {n === 1 ? 'Next passage' : `Next ${n} passages`}
                </DropdownMenu.Item>
              ))}
              <DropdownMenu.Separator className="my-1 h-px bg-border" />
              <DropdownMenu.Item className={menuItem} onSelect={() => bb.next(1, false)}>
                Read without discussing
              </DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      </div>
    </div>
  )
}

function GoTo({ total, disabled, onGo }: { total: number; disabled: boolean; onGo: (n: number) => void }) {
  const [open, setOpen] = useState(false)
  const [value, setValue] = useState('')
  const n = Number(value)
  const valid = /^\d+$/.test(value.trim()) && n >= 1 && n <= total
  return (
    <Popover.Root
      open={open}
      onOpenChange={(o) => {
        setOpen(o)
        setValue('')
      }}
    >
      <Popover.Trigger asChild>
        <Button disabled={disabled}>Go to…</Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content side="top" sideOffset={6} className={`${floating} p-4`}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (!valid) return
              setOpen(false)
              onGo(n)
            }}
          >
            <label className="text-small text-muted" htmlFor="goto">
              View passage (1–{total})
            </label>
            <div className="mt-2 flex gap-2">
              <input
                id="goto"
                inputMode="numeric"
                autoComplete="off"
                value={value}
                onChange={(e) => setValue(e.target.value)}
                className="h-9 w-28 rounded-lg border border-border bg-paper px-3"
              />
              <Button kind="primary" type="submit" disabled={!valid}>
                View
              </Button>
            </div>
            <p className="mt-2 text-small text-muted">Your place stays where it is.</p>
          </form>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

function NoFile({ title, progress, name }: { title: string; progress: string; name: string }) {
  return (
    <section aria-label="Passage" className="h-full overflow-y-auto bg-paper px-10 py-6.5">
      <h1 className="font-book text-title font-semibold">{title}</h1>
      <p className="mt-1 text-small text-muted">{progress ? `You’re at: ${progress}` : 'No position recorded yet'}</p>
      <div className="mt-6 max-w-160 space-y-3">
        <p>This book has no file attached, so there’s no text to show. You can still talk about it.</p>
        <p className="text-muted">
          Tell {name} where you are, e.g. “I finished chapter 4”. To read it here, put a .txt or .pdf file in the books
          folder and say e.g. “attach the file middlemarch.pdf”.
        </p>
      </div>
    </section>
  )
}

function NoBook({ bb }: { bb: BookBuddy }) {
  const { books, name } = bb.state!
  return (
    <section
      aria-label="Passage"
      className="flex h-full flex-col items-center justify-center gap-4 bg-paper p-10 text-center"
    >
      <h1 className="font-book text-title font-semibold">
        {books.length ? 'Choose a book to read' : 'Add a book to start reading'}
      </h1>
      {books.length ? (
        <div className="flex max-w-full flex-col gap-2">
          {books.map((b) => (
            <Button key={b.id} disabled={!bb.connected || !!bb.state!.job} onClick={() => bb.switchBook(b.id)}>
              <span className="truncate">{b.title}</span>
            </Button>
          ))}
        </div>
      ) : (
        <>
          <p className="max-w-120 text-muted">
            Put a .txt or .pdf file in the books folder, then add it here, or tell {name}, e.g. “add Middlemarch by
            George Eliot, the file is middlemarch.pdf”. A paper book needs only its title.
          </p>
          <Button kind="primary" disabled={!bb.connected} onClick={() => bb.openLibrary('add')}>
            Add book
          </Button>
        </>
      )}
    </section>
  )
}
