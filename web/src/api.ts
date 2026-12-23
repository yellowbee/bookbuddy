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
  fully_studied: boolean // every section studied and the reader's guide written
}

export interface Job {
  id: number
  kind: 'input' | 'command' | 'next' | 'move' | 'switch' | 'word' | 'add' | 'import' | 'remove'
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
  study_about: StudyAbout | null // what that studying is for
  session: number | null // the book a study session (Study book) is studying, if any
  ollama: boolean
  name: string
  importing: Importing | null
}

/** What background studying is working on: a section (numbered from 1), or a book's reader's guide. */
export type StudyAbout =
  | { book_id: number; section: number; chapter: string; guide?: undefined }
  | { book_id: number; guide: true }

/** A book being imported from the Library: reading the file, indexing its passages, then saving. */
export interface Importing {
  title: string
  file: string
  step: 'reading' | 'indexing' | 'saving'
  done: number // passages indexed
  total: number
}

export interface NewBook {
  title: string
  author: string
  file: string | null // in the books folder; null for a paper book
  start: boolean // make it the current book
}

/** What removing a book would delete. counts: {"passages": 120, "chat messages": 14, …}. */
export interface Removal {
  book_id: number
  title: string
  counts: Record<string, number>
}

export interface Passage {
  book_id: number
  book: string
  passage: number
  total: number
  chapter: string
  section: number | null
  sections: number
  label: string | null // the section's label from studying it; null until then
  text: string
}

/** Passages that contain a text exactly: the first 5 in book order, and how many there are in all. */
export interface SearchResults {
  count: number
  results: {
    passage: number
    chapter: string
    before: string // the text around the first match, on one line ("…" where it's cut)
    match: string
    after: string
  }[]
}

/** A study section of a book. Passage numbers are 1-based. */
export interface Section {
  section: number
  start: number
  end: number
  part: string // "" when the book has no parts
  chapter: string
  state: 'studied' | 'unstudied' | 'back_matter' | 'hidden' // hidden: ahead of you, in spoiler-safe mode
  label: string | null // only for studied sections (may still be coming)
  discussed: number // messages about it
  here: boolean // holds the current passage
}

export interface Word {
  id: number
  word: string // Japanese words: the dictionary form
  notes: string | null
  form?: string | null // Japanese: as it appears in the passage
  kind?: 'word' | 'phrase' | null // Japanese only
}

/** A word of a Japanese selection, to choose in the Save as words list. */
export interface Piece {
  text: string // as it appears in the passage
  word: string // dictionary form
  reading: string // of the dictionary form, in hiragana
  pos: string
  minor: boolean // a particle or ending
  joined: boolean // a dictionary word made of the pieces after it (灯台守 = 灯台 + 守)
}

/** What Save sends: a selection as /addwords takes it; or, for Japanese, a phrase or chosen words. */
export type NewWord = { text: string; kind?: 'phrase' } | { kind: 'words'; words: { word: string; form: string }[] }

export interface Note {
  id: number
  text: string
  added: string | null // "YYYY-MM-DD HH:MM"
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
  | { type: 'study'; studying: boolean; about: StudyAbout | null }
  | { type: 'session'; book_id: number | null }
  | { type: 'ollama'; ok: boolean }
  | { type: 'notice'; text: string; kind: string }
  | { type: 'changed' }
  | { type: 'import'; importing: Importing | null }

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
  search: (book: number, text: string) =>
    get<SearchResults>(`/books/${book}/search?text=${encodeURIComponent(text)}`),
  sections: (book: number, all: boolean) => get<Section[]>(`/books/${book}/sections${all ? '?all=true' : ''}`),
  words: (book: number, n: number) => get<Word[]>(`/books/${book}/passages/${n}/words`),
  /** Saved words of a passage that match a selection, in any form. */
  findWord: (book: number, n: number, text: string) =>
    get<Word[]>(`/books/${book}/passages/${n}/words/find?text=${encodeURIComponent(text)}`),
  /** The words of a Japanese selection, to choose from. */
  splitWords: (book: number, n: number, text: string) =>
    get<Piece[]>(`/books/${book}/passages/${n}/words/split?text=${encodeURIComponent(text)}`),
  notes: (book: number, n: number) => get<Note[]>(`/books/${book}/passages/${n}/notes`),
  history: (book: number | null, n: number | null) =>
    get<Message[]>(
      book === null ? '/history' : n === null ? `/books/${book}/history` : `/books/${book}/passages/${n}/history`,
    ),
  send: (place: Place, text: string) => post<JobStarted>('/input', { ...place, text }),
  next: (place: Place, count: number, discuss: boolean) => post<JobStarted>('/next', { ...place, count, discuss }),
  saveWord: (place: Place, word: NewWord) => post<JobStarted>('/words', { ...place, ...word }),
  /** Delete a word saved under the current passage (right away; no job). */
  deleteWord: (place: Place, id: number) =>
    request<{ deleted: number }>(`/words/${id}?book_id=${place.book_id}&passage=${place.passage}`, {
      method: 'DELETE',
    }),
  /** Add one of your own notes to the current passage (right away; no job). */
  addNote: (place: Place, text: string) => post<{ id: number }>('/notes', { ...place, text }),
  deleteNote: (place: Place, id: number) =>
    request<{ deleted: number }>(`/notes/${id}?book_id=${place.book_id}&passage=${place.passage}`, {
      method: 'DELETE',
    }),
  move: (place: Place, to: number) => post<JobStarted>('/move', { ...place, to }),
  switchBook: (book: number) => post<JobStarted>(`/books/${book}/current`),
  bookFiles: () => get<{ folder: string; files: string[] }>('/books/files'),
  /** A paper book is added at once (a job); a file is imported in the background. */
  addBook: (book: NewBook) => post<JobStarted | { importing: true }>('/books', book),
  /** What removing a book would delete: {what: how many}. */
  removal: (book: number) => get<Removal>(`/books/${book}/removal`),
  removeBook: (book: number) => request<JobStarted>(`/books/${book}?confirmed=true`, { method: 'DELETE' }),
  cancelImport: () => post<{ stopped: boolean }>('/import/cancel'),
  cancel: (job: number) => post<{ stopped: boolean }>(`/jobs/${job}/cancel`),
  activity: (draft: boolean) => post<object>('/activity', { draft }),
  checkOllama: () => post<{ ok: boolean }>('/ollama/check'),
  /** Study book (on) or Stop study. */
  study: (on: boolean) =>
    on ? post<{ session: number }>('/study') : request<{ session: null }>('/study', { method: 'DELETE' }),
}

/** Whether a job is explaining this word now (its `what` reads "Explaining 1/2: word"). */
export const isExplaining = (job: Job | null | undefined, word: string) =>
  job?.kind === 'word' && job.what.endsWith(`: ${word.slice(0, 30)}`)

/** Kana or kanji: Japanese text, whose words are found and saved differently (japanese_processing.md, 6). */
export const isJapanese = (text: string) => /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/.test(text)
