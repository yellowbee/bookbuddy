// The server's API. Passage numbers are 1-based everywhere in the UI.

export interface Book {
  id: number
  title: string
  author: string
  status: string
  progress: string
  passages: number
  sections: number
  studied: number
  current: boolean
}

export interface CurrentBook extends Book {
  started: boolean
  next: number | null // the passage Next would show; null at the end (or without a file)
}

export interface Job {
  id: number
  kind: 'input' | 'command' | 'next' | 'move' | 'switch' | 'word'
  phase: 'working' | 'studying' | 'replying'
  what: string // what is being studied or explained
  book_id: number | null
  passage: number | null // where the reply will be filed
  from_book: number | null
  from_passage: number | null // where the user's message is filed
  user_text: string | null
  text: string // the reply so far
  last_message: number // later messages are part of this job
  seconds: number // how long this phase has taken
  since?: number // when this phase started, on this clock
}

export interface AppState {
  books: Book[]
  book: CurrentBook | null
  passage: number | null // the current passage: the user's place
  job: Job | null
  studying: boolean
  ollama: boolean
  name: string
}

export interface Passage {
  book_id: number
  book: string
  passage: number
  total: number
  chapter: string
  section: number | null
  sections: number
  text: string
}

export interface Word {
  id: number
  word: string
  notes: string | null
}

export interface Note {
  id: number
  text: string
}

export interface Message {
  id: number
  ts: string
  role: 'user' | 'assistant'
  text: string
  proactive: boolean
}

export type ServerEvent =
  | { type: 'hello' }
  | { type: 'job'; job: Job }
  | {
      type: 'job_end'
      id: number
      kind: Job['kind']
      state: 'done' | 'stopped' | 'failed'
      error: string | null
      restore: string | null
      replied: boolean
      book_id: number | null
      passage: number | null
    }
  | { type: 'token'; id: number; at: number; text: string }
  | { type: 'place'; book_id: number | null; passage: number | null; shown: number[] }
  | { type: 'study'; studying: boolean }
  | { type: 'ollama'; ok: boolean }
  | { type: 'notice'; text: string; kind: string }
  | { type: 'changed' }

export class ApiError extends Error {
  code: string
  constructor(code: string, text: string) {
    super(text)
    this.code = code
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response
  try {
    r = await fetch('/api' + path, init)
  } catch {
    throw new ApiError('offline', 'Lost connection to Book Buddy.')
  }
  if (!r.ok) {
    const detail = (await r.json().catch(() => null))?.detail
    throw new ApiError(detail?.code ?? 'error', detail?.text ?? `The server answered ${r.status}.`)
  }
  return r.json()
}

const get = <T>(path: string) => request<T>(path)
const post = <T>(path: string, body: object = {}) =>
  request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

/** Where the user is, as this tab knows it; the server refuses if that has changed. */
export interface Place {
  book_id: number | null
  passage: number | null
}

export type JobStarted = { job: number }

export const api = {
  state: () => get<AppState>('/state'),
  passage: (book: number, n: number) => get<Passage>(`/books/${book}/passages/${n}`),
  words: (book: number, n: number) => get<Word[]>(`/books/${book}/passages/${n}/words`),
  /** Saved words of a passage that match a selection, in any form. */
  findWord: (book: number, n: number, text: string) =>
    get<Word[]>(`/books/${book}/passages/${n}/words/find?text=${encodeURIComponent(text)}`),
  notes: (book: number, n: number) => get<Note[]>(`/books/${book}/passages/${n}/notes`),
  history: (book: number | null, n: number | null) =>
    get<Message[]>(
      book === null ? '/history' : n === null ? `/books/${book}/history` : `/books/${book}/passages/${n}/history`,
    ),
  send: (place: Place, text: string) => post<JobStarted>('/input', { ...place, text }),
  next: (place: Place, count: number, discuss: boolean) => post<JobStarted>('/next', { ...place, count, discuss }),
  saveWord: (place: Place, text: string) => post<JobStarted>('/words', { ...place, text }),
  move: (place: Place, to: number) => post<JobStarted>('/move', { ...place, to }),
  switchBook: (book: number) => post<JobStarted>(`/books/${book}/current`),
  cancel: (job: number) => post<{ stopped: boolean }>(`/jobs/${job}/cancel`),
  activity: (draft: boolean) => post<object>('/activity', { draft }),
  checkOllama: () => post<{ ok: boolean }>('/ollama/check'),
}

/** Whether a job is explaining this word now (its `what` reads "Explaining 1/2: word"). */
export const isExplaining = (job: Job | null | undefined, word: string) =>
  job?.kind === 'word' && job.what.endsWith(`: ${word.slice(0, 30)}`)
