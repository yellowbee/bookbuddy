import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Popover } from 'radix-ui'
import { useEffect, useRef, useState } from 'react'
import { api, type SearchResults } from '../api'
import { floating } from './ui'

/** Search the book for passages that contain a text exactly. Figma: "Search field" and "Search
 * result row", screen 16 Searching the book. Choosing a result views that passage. */
export function PassageSearch({
  book,
  place,
  disabled,
  onView,
}: {
  book: number
  place: number | null // the user's place, marked in the results
  disabled: boolean
  onView: (n: number) => void
}) {
  const [value, setValue] = useState('')
  const [query, setQuery] = useState('') // value, once typing pauses
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0) // the result Enter opens
  const input = useRef<HTMLInputElement>(null)
  const field = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const t = setTimeout(() => setQuery(value.trim()), 250)
    return () => clearTimeout(t)
  }, [value])
  useEffect(() => setActive(0), [query])

  const { data, error, isFetching } = useQuery({
    queryKey: ['search', book, query],
    queryFn: () => api.search(book, query),
    enabled: query !== '',
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
  const results = data?.results ?? []
  const shown = open && value.trim() !== ''

  const choose = (n: number) => {
    setOpen(false)
    input.current?.blur()
    onView(n)
  }

  return (
    <Popover.Root open={shown} onOpenChange={setOpen}>
      <Popover.Anchor asChild>
        <div
          ref={field}
          className="flex h-9 w-60 shrink-0 items-center gap-2 rounded-lg border border-border bg-paper pr-2 pl-3 focus-within:border-accent"
        >
          <SearchIcon />
          <input
            ref={input}
            type="search"
            role="combobox"
            aria-label="Search this book"
            aria-expanded={shown}
            aria-controls="search-results"
            aria-activedescendant={shown && results.length ? `search-result-${active}` : undefined}
            placeholder="Search this book"
            autoComplete="off"
            spellCheck={false}
            disabled={disabled}
            value={value}
            onChange={(e) => {
              setValue(e.target.value)
              setOpen(true)
            }}
            onFocus={() => setOpen(true)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault()
                setOpen(true)
                const step = e.key === 'ArrowDown' ? 1 : -1
                setActive((a) => (results.length ? (a + step + results.length) % results.length : 0))
              } else if (e.key === 'Enter' && shown && results[active] && query === value.trim()) {
                e.preventDefault()
                choose(results[active].passage)
              } else if (e.key === 'Escape' && !shown) {
                setValue('')
              }
            }}
            className="min-w-0 flex-1 bg-transparent text-body outline-none placeholder:text-muted [&::-webkit-search-cancel-button]:hidden"
          />
          {value && (
            <button
              type="button"
              aria-label="Clear search"
              className="rounded-md px-1 text-[18px] leading-5 text-muted hover:text-ink"
              onClick={() => {
                setValue('')
                setQuery('')
                input.current?.focus()
              }}
            >
              ×
            </button>
          )}
        </div>
      </Popover.Anchor>
      <Popover.Portal>
        <Popover.Content
          side="top"
          align="end"
          sideOffset={6}
          onOpenAutoFocus={(e) => e.preventDefault()} // typing stays in the field
          onInteractOutside={(e) => field.current?.contains(e.target as Node) && e.preventDefault()}
          className={`${floating} w-[510px] max-w-[calc(100vw-2rem)] p-1.5`}
        >
          <p className="px-3 py-1.5 text-small text-muted" role="status">
            {error ? <span className="text-danger">{error.message}</span> : summary(data, query, isFetching)}
          </p>
          {results.length > 0 && (
            <ul id="search-results" role="listbox" aria-label="Passages found" className="space-y-0.5">
              {results.map((r, i) => (
                <ResultRow
                  key={r.passage}
                  id={`search-result-${i}`}
                  result={r}
                  current={r.passage === place}
                  active={i === active}
                  onHover={() => setActive(i)}
                  onChoose={() => choose(r.passage)}
                />
              ))}
            </ul>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

function summary(data: SearchResults | undefined, query: string, fetching: boolean) {
  if (!data || (fetching && !data.results.length)) return 'Searching…'
  const quoted = `“${query}”`
  const { count } = data
  if (count === 0) return `No passage contains ${quoted}.`
  if (count === 1) return `1 passage contains ${quoted}.`
  return `${count} passages contain ${quoted}.` + (count > data.results.length ? ' Showing the first 5.' : '')
}

function ResultRow({
  id,
  result: r,
  current,
  active,
  onHover,
  onChoose,
}: {
  id: string
  result: SearchResults['results'][number]
  current: boolean
  active: boolean
  onHover: () => void
  onChoose: () => void
}) {
  const bg = current ? 'bg-accent-soft' : active ? 'bg-app' : ''
  return (
    <li
      id={id}
      role="option"
      aria-selected={active}
      onMouseEnter={onHover}
      onMouseDown={(e) => e.preventDefault()} // keep focus in the field until chosen
      onClick={onChoose}
      className={`cursor-pointer rounded-lg px-3 py-2 ${bg} ${current && active ? 'ring-1 ring-accent' : ''}`}
    >
      <div className="flex items-center gap-2">
        <span className={`shrink-0 text-[14px] leading-5 font-medium ${current ? 'text-accent' : ''}`}>
          Passage {r.passage}
          {current && <span className="sr-only"> (your place)</span>}
        </span>
        <span className="truncate text-small text-muted">{r.chapter}</span>
      </div>
      <p className="truncate text-body">
        {r.before}
        <mark className="bg-transparent font-semibold text-accent">{r.match}</mark>
        {r.after}
      </p>
    </li>
  )
}

const SearchIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden className="shrink-0 text-muted">
    <circle cx="11" cy="11" r="7" stroke="currentColor" strokeWidth="2" />
    <path d="M20 20l-3.6-3.6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
  </svg>
)
