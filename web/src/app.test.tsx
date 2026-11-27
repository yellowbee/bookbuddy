import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { App } from './App'
import { cleanSelection } from './components/WordPopover'
import { addToken } from './useBookBuddy'

// The server, as far as these tests need it. (The main flows run for real in e2e/.)
const book = {
  id: 1, title: 'The Lamp', author: '', status: 'reading', progress: '', passages: 7, sections: 2, studied: 2,
  current: true, started: true, next: 4 as number | null,
}
let state: Record<string, unknown>
let history: object[]
let posts: { path: string; body: unknown }[]
let source: FakeSource

class FakeSource {
  static CLOSED = 2
  readyState = 1
  onmessage?: (m: { data: string }) => void
  onerror?: () => void
  constructor() {
    source = this
    setTimeout(() => this.emit({ type: 'hello' }))
  }
  emit(e: object) {
    this.onmessage?.({ data: JSON.stringify(e) })
  }
  close() {}
}

beforeEach(() => {
  localStorage.clear()
  state = { books: [book], book, passage: 3, job: null, studying: false, ollama: true, name: 'Page' }
  history = []
  posts = []
  vi.stubGlobal('EventSource', FakeSource)
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    const path = url.replace('/api', '')
    if (init?.method === 'POST') {
      posts.push({ path, body: JSON.parse(String(init.body)) })
      return Response.json({ job: 1 })
    }
    if (path === '/state') return Response.json(state)
    if (path.endsWith('/history')) return Response.json(history)
    if (path.includes('/search?')) {
      const text = new URL(path, 'http://x').searchParams.get('text')!
      const results = text === 'lamp' ? [2, 3, 5, 6, 7].map((n) => ({ passage: n, chapter: `Chapter ${n}`, before: '…lit the ', match: text, after: ` ${n}.` })) : []
      return Response.json({ count: results.length ? 9 : 0, results })
    }
    if (path.includes('/sections')) {
      const all = path.includes('all=true')
      const row = (section: number, start: number, end: number, part: string, chapter: string, state: string, label: string | null, here = false) =>
        ({ section, start, end, part, chapter, state, label, discussed: section === 2 ? 5 : 0, here })
      return Response.json([
        row(1, 1, 1, '', 'Preface', 'studied', 'Opening words'),
        row(2, 2, 3, 'Part I', 'Chapter 1', 'studied', 'Lighting the lamp', true),
        row(3, 4, 5, 'Part I', 'Chapter 2', 'unstudied', null),
        all ? row(4, 6, 6, 'Part II', 'Chapter 3', 'studied', 'The storm') : row(4, 6, 6, 'Part II', 'Chapter 3', 'hidden', null),
        row(5, 7, 7, '', 'Index', 'back_matter', null),
      ])
    }
    if (/words|notes/.test(path)) return Response.json([])
    const n = Number(path.split('/').at(-1))
    return Response.json({ book_id: 1, book: 'The Lamp', passage: n, total: 7, chapter: 'One', section: 1, sections: 2, text: `Text ${n}` })
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const show = async () => {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App />
    </QueryClientProvider>,
  )
  await screen.findByText(/^Text |no file attached|start reading|Choose a book/)
  await screen.findByText('Page: idle', {}, { timeout: 1000 }).catch(() => {})
}
// (without layout, the split's drag handle would catch the click of userEvent.type)
const typeIn = async (box: HTMLElement, keys: string) => {
  act(() => box.focus())
  await userEvent.keyboard(keys)
}
const job = {
  id: 1, kind: 'input', phase: 'replying', what: '', book_id: 1, passage: 3, from_book: 1, from_passage: 3,
  user_text: 'hi', text: '', last_message: 5, seconds: 0,
}

test('pieces of a reply', () => {
  expect(addToken('ab', 2, 'c')).toBe('abc')
  expect(addToken('abc', 2, 'c')).toBe('abc') // already had it
  expect(addToken('a', 2, 'c')).toBe(null) // one is missing
})

test('a selection becomes one word or phrase', () => {
  expect(cleanSelection(' «поплёлся», ')).toBe('поплёлся')
  expect(cleanSelection('oil,\ncan')).toBe('oil can') // commas would split it into two words
  expect(cleanSelection('far-off')).toBe('far-off')
  expect(cleanSelection(' , ')).toBe('')
  expect(cleanSelection('one two three four five six seven')).toBe('') // a sentence, not a phrase
})

test('a reply never shows as HTML or loads images', async () => {
  history = [{ id: 1, ts: '', role: 'assistant', proactive: false, text: '<b>x</b> ![i](http://evil.example/i.png) **bold** <script>1</script>' }]
  await show()
  await screen.findByText('bold')
  const reply = document.querySelector('.reply')!
  expect(reply.querySelector('img, script, b')).toBe(null)
  expect(reply.querySelector('strong')).not.toBe(null)
})

test('a missing piece reloads the state', async () => {
  await show()
  await act(async () => source.emit({ type: 'job', job }))
  state = { ...state, job: { ...job, text: 'one two' } }
  act(() => source.emit({ type: 'token', id: 1, at: 4, text: 'two' }))
  expect(await screen.findByText('one two')).toBeTruthy()
})

test('Enter sends, Shift+Enter starts a line, nothing is sent while busy', async () => {
  await show()
  const box = screen.getByRole('textbox')
  await typeIn(box, 'a{Shift>}{Enter}{/Shift}b{Enter}')
  const sent = posts.filter((p) => p.path === '/input')
  expect(sent).toEqual([{ path: '/input', body: { book_id: 1, passage: 3, text: 'a\nb' } }])
  await act(async () => source.emit({ type: 'job', job }))
  await typeIn(box, 'c{Enter}')
  expect(posts.filter((p) => p.path === '/input')).toHaveLength(1)
  expect((box as HTMLTextAreaElement).value).toBe('c')
})

test('searching the book, and viewing a passage found', async () => {
  await show()
  const box = screen.getByRole('combobox', { name: 'Search this book' })
  await typeIn(box, 'lamp')
  expect(await screen.findByText('9 passages contain “lamp”. Showing the first 5.')).toBeTruthy()
  const rows = screen.getAllByRole('option')
  expect(rows.map((r) => r.textContent)).toEqual([
    'Passage 2Chapter 2…lit the lamp 2.', 'Passage 3 (your place)Chapter 3…lit the lamp 3.',
    'Passage 5Chapter 5…lit the lamp 5.', 'Passage 6Chapter 6…lit the lamp 6.', 'Passage 7Chapter 7…lit the lamp 7.',
  ])
  await userEvent.keyboard('{ArrowDown}{ArrowDown}{Enter}') // the third: passage 5
  expect(await screen.findByText('Text 5')).toBeTruthy()
  expect(screen.getByText(/Viewing passage 5\. Your place is 3\./)).toBeTruthy()
  expect(screen.queryByRole('listbox')).toBeNull() // closed; the text stays in the box
  expect((box as HTMLInputElement).value).toBe('lamp')

  await typeIn(box, '{Backspace}x') // "lamx"
  expect(await screen.findByText('No passage contains “lamx”.')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'Clear search' }))
  expect((box as HTMLInputElement).value).toBe('')
  expect(screen.queryByText(/lamx/)).toBeNull() // cleared: no results shown
})

test('a passage found can be clicked', async () => {
  await show()
  await typeIn(screen.getByRole('combobox', { name: 'Search this book' }), 'lamp')
  await userEvent.click(await screen.findByText('Chapter 7'))
  expect(await screen.findByText('Text 7')).toBeTruthy()
})

test('the sections, and viewing one', async () => {
  await show()
  await userEvent.click(screen.getByRole('button', { name: 'Sections' }))
  const dialog = await screen.findByRole('dialog', { name: 'Sections' })
  expect(await within(dialog).findByText(/3 of 4 studied/)).toBeTruthy()
  const rows = within(dialog).getAllByRole('button', { name: /^S\d/ })
  expect(rows.map((r) => r.textContent)).toEqual([
    'S1Preface: Opening wordspassage 1✓ Studied',
    'S2Chapter 1: Lighting the lamppassages 2–3 · 5 messages · you are here✓ Studied',
    'S3Chapter 2passages 4–5Not studied yet',
    'S4Chapter 3: Ahead of you: label hiddenpassage 6✓ Studied',
    'S5Indexpassage 7Back matter',
  ])
  expect(rows[1].getAttribute('aria-current')).toBe('true')
  await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Show labels ahead of you' }))
  expect(await within(dialog).findByText(/The storm/)).toBeTruthy()
  await userEvent.click(within(dialog).getByText('Chapter 2'))
  expect(await screen.findByText('Text 4')).toBeTruthy() // only viewed: no move was posted
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(posts).toEqual([])
})

test('a paper book has no sections to show', async () => {
  const paper = { ...book, passages: 0, sections: 0, studied: 0 }
  state = { ...state, books: [paper], book: paper, passage: null }
  await show()
  expect(screen.getByRole('button', { name: 'Sections' }).hasAttribute('disabled')).toBe(true)
})

test('a typed command does not ask about going back', async () => {
  await show()
  await userEvent.click(screen.getByRole('button', { name: 'Forward' }))
  await screen.findByText('Text 4')
  await typeIn(screen.getByRole('textbox'), '/books{Enter}')
  expect(screen.queryByRole('alertdialog')).toBe(null)
  expect(posts.at(-1)).toEqual({ path: '/input', body: { book_id: 1, passage: 3, text: '/books' } })
})

test('at the end of the book there is no next passage', async () => {
  state = { ...state, passage: 7, book: { ...book, next: null } }
  await show()
  expect((await screen.findByRole('button', { name: 'End of book' })).hasAttribute('disabled')).toBe(true)
})

test('no books, and no current book', async () => {
  state = { ...state, books: [], book: null, passage: null }
  await show()
  expect(screen.getByText('Add a book to start reading')).toBeTruthy()
  cleanup()
  state = { ...state, books: [book] }
  await show()
  await userEvent.click(screen.getByRole('button', { name: 'The Lamp' }))
  expect(posts.at(-1)?.path).toBe('/books/1/current')
})

test('Ollama not running', async () => {
  state = { ...state, ollama: false }
  await show()
  expect(screen.getByRole('alert').textContent).toContain('You can still read and browse.')
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(posts.at(-1)?.path).toBe('/ollama/check')
  act(() => source.emit({ type: 'ollama', ok: true }))
  await waitFor(() => expect(screen.queryByRole('alert')).toBe(null))
})
