import { useCallback, useState } from 'react'
import { Group, Panel, Separator, useDefaultLayout } from 'react-resizable-panels'
import { ConversationArea } from './components/ConversationArea'
import { Header } from './components/Header'
import { Library } from './components/Library'
import { PassageArea } from './components/PassageArea'
import { Sections } from './components/Sections'
import { Banner } from './components/ui'
import { useBookBuddy } from './useBookBuddy'

export function App() {
  const [draft, showDraft] = useState(() => localStorage.getItem('draft') ?? '')
  const setDraft = useCallback((change: string | ((d: string) => string)) => {
    showDraft((old) => {
      const d = typeof change === 'function' ? change(old) : change
      localStorage.setItem('draft', d)
      return d
    })
  }, [])
  // A message that was stopped or failed before anything appeared comes back to the box.
  const restore = useCallback((text: string) => setDraft((d) => (d.trim() ? `${text}\n${d}` : text)), [setDraft])
  const bb = useBookBuddy(restore)
  const layout = useDefaultLayout({ id: 'split', storage: localStorage })

  return (
    <div className="flex h-full flex-col">
      <Header bb={bb} />
      <Library bb={bb} />
      <Sections bb={bb} />
      {bb.connected === false ? (
        <Banner text="Lost connection to Book Buddy. Reconnecting…" action="Reconnect now" onAction={bb.reconnect} />
      ) : (
        bb.state?.ollama === false && (
          <Banner
            text={`Ollama isn’t running, so ${bb.state.name} can’t reply. You can still read and browse.`}
            action="Try again"
            onAction={bb.checkOllama}
          />
        )
      )}
      <main className="min-h-0 flex-1">
        <Group orientation="horizontal" className="h-full" {...layout}>
          <Panel id="passage" defaultSize="55" minSize="30" className="h-full">
            <PassageArea bb={bb} />
          </Panel>
          <Separator
            aria-label="Resize the two areas"
            className="w-px bg-border outline-offset-0 hover:bg-accent data-[separator=active]:bg-accent"
          />
          <Panel id="conversation" defaultSize="45" minSize="25" className="h-full">
            <ConversationArea bb={bb} draft={draft} setDraft={setDraft} />
          </Panel>
        </Group>
      </main>
    </div>
  )
}
