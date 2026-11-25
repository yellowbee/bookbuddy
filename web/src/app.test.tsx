import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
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
