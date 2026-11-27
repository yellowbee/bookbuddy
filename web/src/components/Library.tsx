import { useQuery } from '@tanstack/react-query'
import { Dialog } from 'radix-ui'
import { useState, type FormEvent } from 'react'
import { api, ApiError, type Book } from '../api'
import type { BookBuddy } from '../useBookBuddy'
import { Button } from './ui'

const LATER = 'Not available in the browser yet'

/** The Library (Figma 07): the books, to switch between, and Add book. */
export function Library({ bb }: { bb: BookBuddy }) {
  const open = bb.library !== null
  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && bb.openLibrary(null)}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed top-1/2 left-1/2 z-50 max-h-[calc(100vh-64px)] w-180 max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-2xl border border-border bg-raised p-6 shadow-xl"
        >
          {bb.library === 'add' ? <AddBook bb={bb} /> : <Books bb={bb} />}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

function Books({ bb }: { bb: BookBuddy }) {
  const { state, connected } = bb
  const books = state?.books ?? []
  const busy = !!state?.job
  return (
    <>
      <Dialog.Title className="font-book text-dialog font-semibold">Library</Dialog.Title>
      {books.length ? (
        <ul aria-label="Books" className="mt-4 flex flex-col gap-1">
          {books.map((b) => (
            <li key={b.id}>
              <button
                type="button"
                aria-current={b.current || undefined}
                disabled={b.current || busy || !connected}
                onClick={() => {
                  void bb.switchBook(b.id)
                  bb.openLibrary(null)
                }}
                className={`flex w-full items-baseline gap-3 rounded-lg px-3 py-2.5 text-left enabled:hover:bg-accent-soft ${b.current ? 'bg-accent-soft' : ''}`}
              >
                <span className="w-8 shrink-0 text-small text-muted">#{b.id}</span>
                <span className="min-w-0 flex-1 truncate font-medium">{b.title}</span>
                <span className="shrink-0 text-small text-muted">{describe(b)}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-4 text-muted">No books yet. Add one to start reading.</p>
      )}
      {busy && <p className="mt-3 text-small text-muted">You can switch books once {state?.name} is done.</p>}
      <div className="mt-4 flex items-center gap-2 border-t border-border pt-4">
        <Button disabled title={LATER}>
          Remove book…
        </Button>
        <span className="flex-1" />
        <Dialog.Close asChild>
          <Button kind="ghost">Close</Button>
        </Dialog.Close>
        <Button kind="primary" disabled={!connected} onClick={() => bb.openLibrary('add')}>
          Add book
        </Button>
      </div>
    </>
  )
}

/** "reading · 5/38 studied", or for a book without a file, "paper book · ch. 4". */
function describe(b: Book) {
  if (!b.passages) return ['paper book', b.progress].filter(Boolean).join(' · ')
  return b.sections ? `${b.status} · ${b.studied}/${b.sections} studied` : b.status
}

/** Add a book: from a file in the books folder (imported in the background), or a paper book. */
function AddBook({ bb }: { bb: BookBuddy }) {
  const files = useQuery({ queryKey: ['book-files'], queryFn: api.bookFiles, staleTime: 0 })
  const [file, setFile] = useState('')
  const [title, setTitle] = useState('')
  const [titled, setTitled] = useState(false) // the title was typed, so choosing a file doesn't change it
  const [author, setAuthor] = useState('')
  const [start, setStart] = useState(true)
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const importing = bb.state?.importing
  const busy = !file && !!bb.state?.job // a paper book is added in the job slot; an import waits for it
  const blocked = (!!file && !!importing) || busy

  const choose = (name: string) => {
    setFile(name)
    if (!titled) setTitle(name ? name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ') : '')
  }
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setSending(true)
    setError('')
    try {
      await api.addBook({ title: title.trim(), author: author.trim(), file: file || null, start })
      bb.openLibrary(null)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err))
    } finally {
      setSending(false)
    }
  }
  const field = 'mt-1.5 h-9 w-full rounded-lg border border-border bg-paper px-3'

  return (
    <form onSubmit={submit}>
      <Dialog.Title className="font-book text-dialog font-semibold">Add book</Dialog.Title>
      <label className="mt-4 block">
        <span className="text-small text-muted">File</span>
        <select value={file} onChange={(e) => choose(e.target.value)} className={field}>
          <option value="">No file: a paper book or e-book</option>
          {files.data?.files.map((f) => (
            <option key={f} value={f}>
              {f}
            </option>
          ))}
        </select>
      </label>
      <p className="mt-1.5 text-small text-muted">
        {files.data && (
          <>
            Put .txt or .pdf files in <span className="break-all text-ink">{files.data.folder}</span>.{' '}
          </>
        )}
        Text files can be in UTF-8, or in an older Russian or Japanese encoding, such as Aozora Bunko&rsquo;s.
      </p>
      <label className="mt-4 block">
        <span className="text-small text-muted">Title</span>
        <input
          required
          value={title}
          onChange={(e) => {
            setTitle(e.target.value)
            setTitled(!!e.target.value)
          }}
          className={field}
        />
      </label>
      <label className="mt-4 block">
        <span className="text-small text-muted">Author (optional)</span>
        <input value={author} onChange={(e) => setAuthor(e.target.value)} className={field} />
      </label>
      <label className="mt-4 flex items-center gap-2.5">
        <input type="checkbox" className="accent-accent" checked={start} onChange={(e) => setStart(e.target.checked)} />
        Start reading it now
      </label>
      {file && (
        <p className="mt-3 text-small text-muted">
          Importing takes a few minutes for a long book. You can keep reading meanwhile.
        </p>
      )}
      {blocked && (
        <p className="mt-3 text-small text-muted">
          {busy
            ? `You can add it once ${bb.state?.name ?? 'Page'} is done.`
            : `“${importing?.title}” is still being imported.`}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-small text-danger">
          {error}
        </p>
      )}
      <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
        <Button kind="ghost" onClick={() => bb.openLibrary('list')}>
          Back
        </Button>
        <Button kind="primary" type="submit" disabled={!title.trim() || sending || blocked || !bb.connected}>
          {file ? 'Import book' : 'Add book'}
        </Button>
      </div>
    </form>
  )
}
