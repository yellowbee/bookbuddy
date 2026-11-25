import { useQuery } from '@tanstack/react-query'
import { AlertDialog } from 'radix-ui'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import { api, type Job, type Message } from '../api'
import type { BookBuddy } from '../useBookBuddy'
import { Button } from './ui'

const EMPTY: Message[] = []
const OPENER = '(read the next passage)'

export function ConversationArea({ bb, draft, setDraft }: { bb: BookBuddy; draft: string; setDraft: (d: string) => void }) {
  const { state, viewed } = bb
  const book = state?.book?.id ?? null
  const { data: history = EMPTY } = useQuery({
    queryKey: ['history', book, viewed],
    queryFn: () => api.history(book, viewed),
    enabled: !!state,
  })
  const job = state?.job ?? null
  const name = state?.name ?? 'Page'
  // While Page replies, the new messages come from the job, so they don't show twice.
  const saved = job?.phase === 'replying' ? history.filter((m) => m.id <= job.last_message) : history
  const showUser = job?.phase === 'replying' && job.user_text && job.from_book === book && job.from_passage === viewed
  const showReply = job && job.phase !== 'working' && job.book_id === book && job.passage === viewed

  const scroller = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true)
  useEffect(() => {
    atEnd.current = true
  }, [book, viewed, job?.id])
  useLayoutEffect(() => {
    const el = scroller.current
    if (el && atEnd.current) el.scrollTop = el.scrollHeight
  }, [history, job?.text, job?.phase, bb.notices, book, viewed])

  return (
    <section aria-label="Conversation" className="flex h-full min-h-0 flex-col bg-app">
      <h2 className="flex items-baseline gap-2 px-8 pt-4 pb-2 font-medium">
        Discussion
        {viewed !== null && <span className="text-small font-normal text-muted">Passage {viewed}</span>}
      </h2>
      <div
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget
          atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
        }}
        className="min-h-0 flex-1 space-y-5 overflow-y-auto px-8 py-2"
        tabIndex={0}
        aria-label="Messages"
      >
        {saved.map((m) =>
          m.role === 'user' ? (
            <Mine key={m.id} text={m.text} />
          ) : (
            <Reply key={m.id} name={m.proactive ? `${name} · check-in` : name} text={m.text} />
          ),
        )}
        {showUser && <Mine text={job.user_text!} />}
        {showReply && <Live job={job} name={name} onStop={() => bb.stop(job.id)} />}
        {bb.notices.map((n) => (
          <div
            key={n.key}
            role={n.kind === 'error' ? 'alert' : 'status'}
            className={`flex items-start gap-3 rounded-xl border border-border bg-raised px-4 py-3 text-small ${n.kind === 'error' ? 'text-danger' : ''}`}
          >
            <span className="min-w-0 flex-1 overflow-x-auto whitespace-pre-wrap">{n.text}</span>
            <button type="button" className="text-muted hover:text-ink" onClick={() => bb.dismiss(n.key)}>
              Dismiss
            </button>
          </div>
        ))}
      </div>
      <Composer bb={bb} draft={draft} setDraft={setDraft} />
    </section>
  )
}

function Mine({ text }: { text: string }) {
  if (text === OPENER) return <p className="text-right text-small text-muted">{text}</p>
  return (
    <div className="ml-auto w-fit max-w-[72%] rounded-xl bg-accent-soft px-3.5 py-2.5">
      <p className="text-label text-muted">You</p>
      <p className="break-words whitespace-pre-wrap">{text}</p>
    </div>
  )
}

function Reply({ name, text }: { name: string; text: string }) {
  return (
    <div>
      <p className="mb-1 text-label font-semibold text-accent">{name}</p>
      <div className="reply break-words">
        {/* Raw HTML stays text, and nothing is loaded from elsewhere: book text could contain anything. */}
        <Markdown
          disallowedElements={['img']}
          components={{
            a: ({ href, children }) => (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            ),
          }}
        >
          {text}
        </Markdown>
      </div>
    </div>
  )
}

function useSeconds(since: number | undefined) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [since])
  return Math.max(0, Math.round((now - (since ?? now)) / 1000))
}

function Live({ job, name, onStop }: { job: Job; name: string; onStop: () => void }) {
  const seconds = useSeconds(job.since)
  if (job.phase === 'studying')
    return (
      <div className="flex items-start gap-4 rounded-xl border border-border bg-raised p-4">
        <div className="flex-1">
          <p className="font-medium text-accent">
            Studying {job.what}… {seconds}s
          </p>
          <p className="mt-1 text-small text-muted">
            {name} is reading this section first. You can type now and send when it finishes.
          </p>
        </div>
        <Button onClick={onStop}>Cancel</Button>
      </div>
    )
  if (job.text.trim()) return <Reply name={name} text={job.text} />
  return (
    <p className="font-medium text-accent">
      {name} is thinking… {seconds}s
    </p>
  )
}

function Composer({ bb, draft, setDraft }: { bb: BookBuddy; draft: string; setDraft: (d: string) => void }) {
  const { state, connected, away } = bb
  const [asking, setAsking] = useState(false)
  const box = useRef<HTMLTextAreaElement>(null)
  const told = useRef(0)
  const job = state?.job ?? null
  const text = draft.trim()
  const ready = !!text && !!connected && !!state && !job

  const type = (value: string) => {
    // Typing frees the model from background studying: at once at the start, then now and then.
    const now = Date.now()
    if (value && (!draft || now - told.current > 3000)) {
      told.current = now
      api.activity(true).catch(() => {})
    }
    setDraft(value)
  }
  const send = async () => {
    const sent = draft
    if (await bb.send(text)) setDraft(sent === latest.current ? '' : latest.current)
  }
  const latest = useRef(draft)
  latest.current = draft
  const submit = () => {
    if (!ready) return
    if (away && !text.startsWith('/')) setAsking(true)
    else void send()
  }

  return (
    <div className="px-8 pb-6">
      {away && state?.passage && <p className="mb-2 text-label font-semibold text-away">About passage {state.passage}, your place</p>}
      <div className="flex items-end gap-3 rounded-xl border border-border bg-raised py-3 pr-3 pl-4 focus-within:border-accent">
        <textarea
          ref={box}
          rows={1}
          value={draft}
          aria-label={`Message ${state?.name ?? 'Page'}`}
          placeholder={`Message ${state?.name ?? 'Page'}, or / for commands`}
          onChange={(e) => type(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              submit()
            }
          }}
          className="field-sizing-content max-h-40 min-h-9 flex-1 resize-none bg-transparent py-[7px] outline-none placeholder:text-muted"
        />
        {job?.phase === 'replying' ? (
          <Button kind="danger" disabled={!connected} onClick={() => bb.stop(job.id)}>
            Stop
          </Button>
        ) : (
          <Button kind="primary" disabled={!ready} onClick={submit}>
            Send
          </Button>
        )}
      </div>
      <AlertDialog.Root open={asking} onOpenChange={setAsking}>
        <AlertDialog.Portal>
          <AlertDialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
          <AlertDialog.Content
            className="fixed top-1/2 left-1/2 z-50 w-115 max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-raised p-6 shadow-xl"
            onCloseAutoFocus={(e) => {
              e.preventDefault()
              box.current?.focus()
            }}
          >
            <AlertDialog.Title className="font-book text-dialog font-semibold">
              Going back to current place: passage {state?.passage}
            </AlertDialog.Title>
            <AlertDialog.Description className="mt-4 text-muted">
              Send your message there? It will be about passage {state?.passage}.
            </AlertDialog.Description>
            <div className="mt-4 flex justify-end gap-2">
              <AlertDialog.Cancel asChild>
                <Button>Cancel</Button>
              </AlertDialog.Cancel>
              <AlertDialog.Action asChild>
                <Button
                  kind="primary"
                  disabled={!ready}
                  onClick={() => {
                    bb.returnToPlace()
                    void send()
                  }}
                >
                  Go back and send
                </Button>
              </AlertDialog.Action>
            </div>
          </AlertDialog.Content>
        </AlertDialog.Portal>
      </AlertDialog.Root>
    </div>
  )
}
