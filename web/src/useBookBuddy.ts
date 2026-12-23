import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  ApiError,
  type AppState,
  type Job,
  type JobStarted,
  type NewWord,
  type Place,
  type ServerEvent,
} from './api'

export interface Notice {
  key: number
  text: string
  kind: string // "error", "status", or the command it answers
}

const withClock = (job: Job): Job => ({ ...job, since: Date.now() - job.seconds * 1000 })

/** The reply after a piece of it arrives; null if a piece is missing (so the state must be reloaded). */
export function addToken(text: string, at: number, piece: string): string | null {
  return at > text.length ? null : text.slice(0, at) + piece
}

/** Everything the screen needs: the server's state, kept live, plus what this tab is viewing. */
export function useBookBuddy(onRestore: (text: string) => void) {
  const qc = useQueryClient()
  const [connected, setConnected] = useState<boolean | null>(null) // null: not known yet
  const [attempt, setAttempt] = useState(0)
  const [viewing, setViewing] = useState<{ book: number; passage: number } | null>(null)
  const [run, setRun] = useState<number[]>([]) // passages that Next showed together
  const [notices, setNotices] = useState<Notice[]>([])
  const [replyReady, setReplyReady] = useState(false)
  const [library, setLibrary] = useState<'list' | 'add' | 'remove' | null>(null) // the Library dialog, if open
  const [sectionsOpen, openSections] = useState(false) // the Sections dialog
  const viewingRef = useRef(viewing)
  viewingRef.current = viewing
  const myJobs = useRef(new Set<number>())
  const ended = useRef(new Map<number, string>()) // jobs that ended before we learned their number
  const noticeKey = useRef(0)
  const restore = useRef(onRestore)
  restore.current = onRestore

  const { data: state } = useQuery({
    queryKey: ['state'],
    queryFn: async () => {
      const s = await api.state()
      return { ...s, job: s.job && withClock(s.job) }
    },
  })

  const patch = useCallback(
    (change: (s: AppState) => Partial<AppState>) =>
      qc.setQueryData<AppState>(['state'], (s) => s && { ...s, ...change(s) }),
    [qc],
  )

  const notify = useCallback((text: string, kind = 'error') => {
    setNotices((all) => [...all, { key: ++noticeKey.current, text, kind }])
  }, [])

  // What's on the passage first, then the state: a finished reply is in the history before the live
  // copy of it (in state.job) goes away.
  const refresh = useCallback(async () => {
    await Promise.all(['history', 'words', 'notes', 'sections'].map((k) => qc.invalidateQueries({ queryKey: [k] })))
    await qc.invalidateQueries({ queryKey: ['state'] })
  }, [qc])

  const show = useCallback((place: { book: number; passage: number } | null) => {
    setViewing(place)
    setRun([])
    if (!place) setReplyReady(false)
  }, [])

  useEffect(() => {
    let closed = false
    let retry: ReturnType<typeof setTimeout>
    const source = new EventSource('/api/events')

    source.onmessage = (m) => {
      const e: ServerEvent = JSON.parse(m.data)
      switch (e.type) {
        case 'hello':
          setConnected(true)
          void qc.invalidateQueries()
          break
        case 'job':
          patch(() => ({ job: withClock(e.job) }))
          break
        case 'token': {
          let missing = false
          patch((s) => {
            const text = s.job?.id === e.id ? addToken(s.job.text, e.at, e.text) : null
            missing = text === null
            return text === null ? {} : { job: { ...s.job!, text } }
          })
          if (missing) void qc.invalidateQueries({ queryKey: ['state'] })
          break
        }
        case 'place':
          patch(() => ({ passage: e.passage }))
          setViewing(null)
          setRun(e.shown.length > 1 ? e.shown : [])
          setReplyReady(false)
          setNotices([])
          void qc.invalidateQueries({ queryKey: ['state'] })
          void qc.invalidateQueries({ queryKey: ['sections'] })
          break
        case 'job_end':
          if (e.error) notify(e.error)
          if (e.replied && viewingRef.current) setReplyReady(true)
          if (e.restore) {
            if (myJobs.current.has(e.id)) restore.current(e.restore)
            else ended.current.set(e.id, e.restore)
          }
          void refresh()
          break
        case 'study':
          patch(() => ({ studying: e.studying, study_about: e.about }))
          // Studying ended or moved on, so a section may be done: its label shows in the Sections
          // list and above its passages.
          void qc.invalidateQueries({ queryKey: ['sections'] })
          void qc.invalidateQueries({ queryKey: ['passage'] })
          break
        case 'session':
          patch(() => ({ session: e.book_id }))
          if (e.book_id === null) void qc.invalidateQueries({ queryKey: ['state'] }) // it may be fully studied now
          break
        case 'ollama':
          patch(() => ({ ollama: e.ok }))
          break
        case 'notice':
          notify(e.text, e.kind)
          break
        case 'changed':
          void refresh()
          break
        case 'import':
          patch(() => ({ importing: e.importing }))
          break
      }
    }
    source.onerror = () => {
      setConnected(false)
      if (source.readyState === EventSource.CLOSED && !closed) retry = setTimeout(() => setAttempt((n) => n + 1), 3000)
    }
    return () => {
      closed = true
      clearTimeout(retry)
      source.close()
    }
  }, [attempt, qc, patch, notify, refresh])

  /** Start something on the server. Returns whether it started. */
  const act = useCallback(
    async (start: () => Promise<JobStarted>): Promise<boolean> => {
      try {
        const { job } = await start()
        myJobs.current.add(job)
        const lost = ended.current.get(job)
        if (lost) restore.current(lost)
        return true
      } catch (e) {
        notify(e instanceof Error ? e.message : String(e))
        if (e instanceof ApiError && e.code === 'moved') void refresh()
        return false
      }
    },
    [notify, refresh],
  )

  /** Change something right away (no job), then reload the lists. Returns whether it worked. */
  const now = (change: () => Promise<unknown>) =>
    change()
      .then(() => (void refresh(), true))
      .catch((e: Error) => {
        notify(e.message)
        void refresh()
        return false
      })

  const book = state?.book ?? null
  const place: Place = { book_id: book?.id ?? null, passage: state?.passage ?? null }
  const away = !!viewing && viewing.book === book?.id && viewing.passage !== state?.passage
  return {
    state,
    connected,
    place,
    away,
    viewed: away ? viewing.passage : (state?.passage ?? null),
    run: away ? [] : run,
    replyReady: away && replyReady,
    notices,
    /** View a passage. Only reads: the user's place and what Page gets stay as they are. */
    view: (passage: number) => book && show(passage === state?.passage ? null : { book: book.id, passage }),
    returnToPlace: () => show(null),
    reconnect: () => setAttempt((n) => n + 1),
    dismiss: (key: number) => setNotices((all) => all.filter((n) => n.key !== key)),
    send: (text: string) => act(() => api.send(place, text)),
    next: (count: number, discuss: boolean) => act(() => api.next(place, count, discuss)),
    /** Save a word or phrase (or chosen Japanese words) under the current passage; then it's explained. */
    saveWord: (word: NewWord) => act(() => api.saveWord(place, word)),
    /** Delete a word saved under the current passage. Returns whether it was deleted. */
    deleteWord: (id: number) => now(() => api.deleteWord(place, id)),
    /** Add one of your own notes to the current passage. Returns whether it was saved. */
    addNote: (text: string) => now(() => api.addNote(place, text)),
    deleteNote: (id: number) => now(() => api.deleteNote(place, id)),
    setCurrent: (passage: number) => act(() => api.move(place, passage)),
    switchBook: (id: number) => act(() => api.switchBook(id)),
    /** Remove a book and everything about it (the user has confirmed). Returns whether it started. */
    removeBook: (id: number) => act(() => api.removeBook(id)),
    library,
    openLibrary: setLibrary,
    sectionsOpen,
    openSections,
    cancelImport: () => api.cancelImport().catch((e: Error) => notify(e.message)),
    stop: (job: number) => api.cancel(job).catch((e: Error) => notify(e.message)),
    checkOllama: () => api.checkOllama().catch((e: Error) => notify(e.message)),
    /** Study book: study the current book nonstop until it's done; or Stop study. */
    study: (on: boolean) =>
      api
        .study(on)
        .then(({ session }) => patch(() => ({ session })))
        .catch((e: Error) => notify(e.message)),
  }
}

export type BookBuddy = ReturnType<typeof useBookBuddy>
