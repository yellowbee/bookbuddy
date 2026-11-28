# Book Buddy Web App: Plan

This is the plan for turning Book Buddy into a web app. The left side shows the passage you're reading; the right side is where you run commands and talk to Page. A local Python server does the work, reusing copies of [book_buddy.py](../ollama/book_buddy.py) and its SQLite database. The current features are described in [book_buddy.md](../ollama/book_buddy.md). Phases 0 and 1 are done, and Phase 2 is built and waiting for a real reading session.

## Contents

1. [Goals and scope](#goals-and-scope)
   - [Requirements](#requirements)
   - [Assumptions](#assumptions)
   - [Not in the first version](#not-in-the-first-version)
2. [Architecture](#architecture)
   - [Overview](#overview)
   - [Tech stack](#tech-stack)
   - [Folder layout](#folder-layout)
3. [UI design](#ui-design)
   - [Layout](#layout)
   - [Passage area](#passage-area)
   - [Current passage and browsing](#current-passage-and-browsing)
   - [Conversation area](#conversation-area)
   - [Feature map](#feature-map)
   - [States to design](#states-to-design)
   - [Components](#components)
   - [Settled design](#settled-design)
     - [Visual style](#visual-style)
     - [Fonts](#fonts)
     - [Colors](#colors)
     - [Main screen](#main-screen)
     - [Viewing another passage](#viewing-another-passage)
     - [Buttons, dialogs and menus](#buttons-dialogs-and-menus)
     - [Screens](#screens)
     - [Not drawn yet](#not-drawn-yet)
4. [Backend design](#backend-design)
   - [Reusing book_buddy.py](#reusing-book_buddypy)
   - [API](#api)
   - [Live events](#live-events)
   - [Running one job at a time](#running-one-job-at-a-time)
   - [Studying and typing](#studying-and-typing)
   - [Stopping a reply](#stopping-a-reply)
   - [Reminders and check-ins](#reminders-and-check-ins)
   - [Database](#database)
   - [One process at a time](#one-process-at-a-time)
   - [Security](#security)
5. [Example flows](#example-flows)
   - [Reading the next passage](#reading-the-next-passage)
   - [Saving a word](#saving-a-word)
6. [Build phases](#build-phases)
   - [Phase 0: Agree on the design](#phase-0-agree-on-the-design)
   - [Phase 1: Prepare the engine](#phase-1-prepare-the-engine)
   - [Phase 2: Read and talk](#phase-2-read-and-talk)
   - [Phase 3: All commands](#phase-3-all-commands)
   - [Phase 4: Background work](#phase-4-background-work)
   - [Phase 5: Polish](#phase-5-polish)
7. [Testing](#testing)
8. [Risks](#risks)
9. [Decisions](#decisions)
10. [Interaction with LLM models](#interaction-with-llm-models)
    - [Messages to Page](#messages-to-page)
       - [System prompt](#system-prompt)
       - [Tool descriptions](#tool-descriptions)
       - [Recent messages](#recent-messages)
    - [Where the current passage appears](#where-the-current-passage-appears)
    - [What is never included](#what-is-never-included)
    - [Other model requests](#other-model-requests)
    - [Selecting text](#selecting-text)
       - [Looking it up](#looking-it-up)
       - [Saving it](#saving-it)
    - [Known limits](#known-limits)

---

## Goals and scope

### Requirements

1. Two main work areas: the **passage** being viewed, and a **conversation** area for that passage's discussion, commands, and talking to the model.
2. The UI covers the features in [Using it](../ollama/book_buddy.md#using-it).
3. A backend server runs the commands, talks to the model, and sends everything the UI renders.
4. UI in React, Tailwind CSS and Radix UI. Backend in Python with SQLite.
5. Reuse as much of [book_buddy.py](../ollama/book_buddy.py) as possible.

### Assumptions

- One user, on this PC, in a browser at `localhost`. No accounts.
- The web app starts from a copy of the existing `book_buddy.db`, so books, discussions, words and notes carry over.
- The copied engine can still run in the terminal, but not at the same time as the server (see [One process at a time](#one-process-at-a-time)).
- What the model sees stays as it is today. Display and management features never shrink its memory. The exceptions are adding the current passage's text when it's missing ([decision 1](#decisions)) and how Next chooses its passage ([decision 7](#decisions)).

### Not in the first version

Access from other devices, several users, a phone layout, new file formats such as EPUB, and full-book scrolling.

## Architecture

### Overview

```
 Browser                          Python server (127.0.0.1)
┌──────────────────────┐        ┌─────────────────────────────────┐
│ React UI             │  HTTP  │ FastAPI                         │
│  passage │ convers.  │ ─────► │  routes, job runner             │
│          │           │ ◄───── │  event stream                   │
└──────────────────────┘  SSE   │            │                    │
                                │            ▼                    │
                                │ book_buddy.py (the engine)      │
                                │  commands, prompts, study loop, │
                                │  reminders, import              │
                                └──────┬──────────────────┬───────┘
                                       ▼                  ▼
                                 book_buddy.db         Ollama
```

The browser holds no book logic. It sends actions over HTTP and gets results and live updates (reply text, study progress, place changes) on one event stream. The server owns the state, so a refresh or a closed tab doesn't interrupt a reply.

### Tech stack

| Part | Choice | Why |
|---|---|---|
| UI | React, TypeScript, Vite | TypeScript catches mismatches with the API; Vite is the usual React build tool |
| Styling | Tailwind CSS | Required |
| Controls | Radix Primitives | Accessible behavior, with Tailwind doing all the styling (Radix Themes would bring a second styling system) |
| Server data | TanStack Query | Caching and refetching when an event says something changed |
| Extras | `react-markdown`, `react-resizable-panels` | Replies contain Markdown; Radix has no split pane |
| Backend | FastAPI, Uvicorn (one worker) | Works with the engine's threads; one worker because its state is in memory |
| Live updates | Server-Sent Events (SSE) | Data flows mostly one way, and browsers reconnect automatically. WebSockets aren't needed |
| Database | SQLite through the engine's `q()` | No ORM, no second connection, no data migration |

In development, Vite serves the UI and proxies `/api` to the server. In normal use, the server also serves the built UI, so there's one command to run and one address to open.

### Folder layout

`bookbuddy/` is the root folder of the application.

```
bookbuddy/
  bookbuddy_app.md      this plan
  pyproject.toml        Python dependencies
  book_buddy.py         engine + terminal version (copied, then edited)
  book_buddy.db         copied from ollama/
  books/                copied from ollama/
  server/               main.py, routes, jobs.py, events.py, schemas.py
  web/                  package.json, src/
  tests/
```

The app doesn't read or change anything in `ollama/`. What it needs is copied:

| From `ollama/` | Copy | Notes |
|---|---|---|
| `book_buddy.py` | At the start of Phase 1 | Finds its database and `books` next to itself, so it needs no path changes |
| `books/` | At the start of Phase 1 | Files you can attach |
| `book_buddy.db` | At the start of Phase 1 for development, and again when you switch over | Close the terminal version and make sure the nightly job isn't running first. The second copy replaces the development database, including any test data |
| `book_buddy.md` | Phase 5 | Then updated for the web app |

`pyproject.toml` is new: the engine's dependencies from `ollama/pyproject.toml` (including the optional `win11toast`) and `httpx`, plus FastAPI and Uvicorn.

The original in `ollama/`, and any scheduled nightly job that runs it, keep working until you switch over. From then on, use only `bookbuddy/`: the two databases don't sync, so anything added in one won't appear in the other. Point the nightly job at `bookbuddy/` too.

## UI design

### Layout

```
┌───────────────────────────────────────────────────────────────────────────┐
│ [War and Peace and War ▾]   Sections   Library   Tasks       ● Page: idle │
├────────────────────────────────────────┬──────────────────────────────────┤
│ Part I › Chapter 1                     │ Discussion                       │
│ section 5/79 · passage 24/614          │                                  │
│                                        │ (passage 24)                     │
│  Passage text, in a comfortable        │ Page: What strikes you about...  │
│  reading width and sans-serif font.    │                    You: I think… │
│                                        │ Page is thinking… 34s    [Stop]  │
│  Select text → Save word | Find | Ask  │                                  │
│                                        │                                  │
│ [◀ Back]   [Go to…]   [Next passage ▶] │                                  │
├────────────────────────────────────────┤                                  │
│ Words (3) │ Notes (1) │ History (8)    ├──────────────────────────────────┤
│ поплёлся  (поплестись, verb) ...   [x] │ Message Page, or / for commands  │
└────────────────────────────────────────┴──────────────────────────────────┘
```

- The split is draggable and remembered, about 55/45 to start.
- Words, notes and history belong to a passage, so they sit under it in tabs. The line between the passage controls and the tabs can be dragged too, and is remembered. **Hide**, or dragging the line nearly to the bottom, leaves only the tab row; clicking a tab or **Show** brings them back at the height they had.
- Sections open in a side sheet. Library and Tasks open as dialogs.
- Light and dark themes. Fonts must cover Cyrillic.

### Passage area

- **Title:** the same one the terminal shows (book, chapter, section, passage).
- **Text:** real paragraphs. The stored text keeps them; the terminal only squeezes them for the screen.
- **Next passage:** runs `/next`. A small menu offers 2 or 3 at once; they're shown one under the other, with the last one marked as current. Next starts a discussion by default; the menu also has **Read without discussing**.
- **Selecting text:** selecting a word or phrase (up to 6 words) in the passage looks it up in the viewed passage's word list, in any form, as `/findwords` matches ("light" finds a saved "lit"). The lookup only reads: no model. Commas, and quotes or punctuation around the selection, are removed, because the word commands treat commas as separators. Longer selections, such as a sentence selected to copy it, show nothing.
  - **Already saved:** a popover under the selection shows the entry as the Words tab has it: the word, its meaning and any conjugation.
  - **Not saved:** a small menu offers **Save word** and **Cancel**. Save word saves it under the current passage and has the model explain it, like `/addwords`. The word appears in the Words tab at once with "Explaining…" and Stop, and the header reads "Explaining <word>". If it can't be explained, it stays, unexplained.
  - Save word is disabled, with the reason, while viewing another passage ("View only. Set this passage as current to save words.") or while Page is busy.
  - Ask (quoting the selection in the message box) is still to come.
- **Books without a file:** shows your recorded position and how to attach a file, instead of text.

### Current passage and browsing

Two things are tracked separately:

- The **current passage** holds your place. It's saved per book.
- The **viewed passage** is the one on screen. It belongs to the browser tab and is usually the current passage.

**The rule:** everything on screen belongs to the viewed passage. Page gets the current passage's text, and gets the viewed passage's text only if that's the current one. (Page's prompt also keeps what it has today, such as study notes, recent messages, and the two passages before your place.)

**Browsing never involves the model.** Going to a passage to view it only reads from the database:

- No request goes to Ollama: no chat, no studying (even if the section isn't studied), no embedding, no word explanation.
- Nothing that goes into the prompt changes: not your place, the section under discussion, or any saved data.
- It doesn't start, cancel or delay a reply or studying already under way, and it doesn't count as activity.

The browser keeps track of the viewed passage and loads it with `GET` requests only. The server isn't told what you're viewing, except to check an action's passage.

Example, with passage 45 current:

| | Viewing 45 | Viewing 50 | After **Set current** on 50 |
|---|---|---|---|
| Passage area | 45 | 50 | 50 |
| Words, notes, history | 45's | 50's | 50's |
| Conversation area | 45's discussion | 50's discussion | 50's discussion |
| Your place | 45 | 45 | 50 |
| Text Page gets | 45 | 45, not 50 | 50 |
| Add or delete words, notes and messages | Yes | No, view only | Yes |

**When the app opens,** it shows the current book at its current passage, which is where you were when it last closed. A refresh does the same. Viewing another passage isn't remembered.

**What changes the viewed passage only:** the back/forward arrows, Go to…, and clicking a section.

**What changes the current passage, and shows it:** Next, **Set current**, a typed `/jump`, switching books (to that book's current passage), and Page moving you when you ask it to.

**Next** always goes to the passage after the *current* one, so after Set current on 50 it shows 51, even if you're viewing another passage. This applies to the button, the command, and Page's tool.

While you view another passage, a bar reads "Viewing passage 50. Your place is 45." with **Return** and **Set current**. If a reply about 45 arrives meanwhile, it's filed under 45 and the bar says it's ready.

**Sending a message while viewing another passage** ([decision 8](#decisions)): the message box reads "About passage 45". Sending first opens a modal: "Going back to current place: passage 45. Send your message there?"

- **Go back and send** returns you to 45 and sends the message, which is about 45 and is filed there.
- **Cancel** (or Esc) keeps you on 50, sends nothing, and keeps your draft.

Typed commands don't open this modal.

**Typed commands while viewing another passage:** `/words`, `/notes` and `/history` without a number list the viewed passage. Adding, finding and deleting ask you to choose Return or Set current first, so nothing is saved under the wrong passage.

**Set current** appears only when the viewed passage isn't the current one. Clicking it:

1. Makes the viewed passage the current one, with your place at it. The bar disappears.
2. Puts its text in the prompt from your next message on, if it isn't there already. It doesn't send a message or start a discussion.
3. Studies its section first if that isn't studied yet, as `/jump` does, with the same progress and Cancel.

It's disabled while a reply is in progress.

### Conversation area

- Shows the saved discussion of the viewed passage, oldest first, and changes when you view another passage. After Next it's empty until the new passage's discussion starts.
- This is only what's displayed. Page still gets up to 30 recent messages, whichever passages they're about.
- Replies stream in word by word. Until the first word, "Page is thinking… Ns" counts up, because a reply takes 45–180 seconds.
- Typing `/` opens a list of commands with their arguments.
- Command results appear here as compact cards, such as a book list or word list, with buttons where useful. They aren't saved as messages, the model never sees them, and they disappear on refresh.
- A bare command name such as `next` asks whether you meant the command. An unknown command shows "Command not found" and isn't sent to the model.
- Enter sends, Shift+Enter starts a new line. A draft survives a refresh.
- Check-ins are marked. `/next` openers show as "(read the next passage)".

### Feature map

Every command can be typed. Most also have a direct control.

| Feature | Command | In the UI |
|---|---|---|
| Next passage | `/next [n]` | Next button |
| Show current passage | `/current` | Return to the current passage |
| Jump to a section | `/jump <n>` | Click a section to browse to it, then Set current |
| List sections | `/sections [book] [all]` | Sections sheet: parts, labels, discussed counts, your place; "Show labels ahead" in spoiler-safe mode |
| Reading list | `/books` | Library dialog, with study progress |
| Switch book | `/switch <book>` | Book menu |
| Remove book | `/remove <book>` | Library, with a confirmation listing what will be deleted |
| Add or attach a book | in conversation | Also an Add book form that lists files in `books` |
| Reply language | `/lang [language]` | Book menu |
| Save words | `/addwords` | Select text, or Words tab |
| Find or add a word | `/findwords` | Select text, or Words tab |
| List words | `/words [passage]` | Words tab |
| Delete words | `/delwords` | Delete button on each word |
| Notes | `/addnote`, `/notes`, `/delnotes` | Notes tab |
| Discussion of a passage | `/history [passage]` | Conversation area and History tab |
| Delete messages | `/delhistory` | Delete button on each message in the History tab |
| Reading tasks | `/tasks` | Tasks dialog: view and cancel; create by talking |
| Study the whole book | `/study [book]`, `/study off` | Study button and progress in the header |
| Condense today's chat | `/nightly` | Command only |
| Help | `/help` | Help dialog |
| Exit | `/quit`, `/exit` | Says you can close the tab; the server keeps running |
| Everything in [Things you can say](../ollama/book_buddy.md#things-you-can-say) | | Conversation, through the model's existing tools |

Deleting a word, note or message happens right away in the terminal. In the UI a stray click is easy, so the delete button asks with a small inline "Delete? Yes / No". Typed delete commands stay immediate.

### States to design

| State | What you see |
|---|---|
| No books yet | Welcome and Add book |
| Reply in progress | Timer, streaming text, Stop; moving your place is disabled |
| Studying for Next or jump | "Studying section 5… 34s" with Cancel; you can type but not send yet |
| Background studying | Quiet header status; typing stops it |
| Importing | Progress status; the rest of the app stays usable |
| Word saved but not explained | Retry button |
| Ollama not running | Banner; reading, notes, and listing still work |
| Server disconnected | Banner, automatic reconnect, then a full refresh of the state |
| End of book | Message and Mark as finished |

### Components

| UI part | Radix primitive |
|---|---|
| Words, Notes, History | Tabs, Scroll Area, Collapsible |
| Book menu, Next menu | Dropdown Menu |
| Sections sheet, Library, Tasks, Help | Dialog |
| Remove book, "Did you mean the command?", "Going back to current place" | Alert Dialog |
| Text selection actions | Popover |
| Study progress | Progress |
| Check-ins and errors | Toast |
| Icon labels | Tooltip |

Command suggestions need a filterable list, which Radix doesn't have. They'd be built on Popover with combobox keyboard handling.

### Settled design

The approved design is in Figma: [Book Buddy Web App – Phase 0 Design](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA), drawn at 1440 × 900. This section describes how it looks; the sections above describe how it behaves. Where the [layout sketch](#layout) differs, follow Figma. The book text and messages in the screens are invented samples.

#### Visual style

A quiet reading page: flat surfaces separated by thin lines, with color used mainly to show meaning. Shadows appear only on things that float above the page, such as dialogs and menus.

- **Green** is for the main action, the selected tab, and your place.
- **Amber** appears only when you're viewing a passage that isn't your current one.
- **Red** is for Stop and for errors.
- Color never carries the meaning alone; there is always text with it.

#### Fonts

| Use | Font | Size / line height |
|---|---|---|
| Book text | Nunito Regular | 19 / 32 px |
| Chapter heading | Nunito SemiBold | 24 / 32 px |
| Dialog heading | Nunito SemiBold | 20 / 28 px |
| Messages and other text | Onest Regular | 14 / 22 px |
| Buttons and emphasized text | Onest Medium | 14 / 20 px |
| Secondary text | Onest Regular | 13 / 18 px |
| Small labels | Onest SemiBold | 12 / 16 px |

Both fonts cover Cyrillic. The app serves the font files itself, so it doesn't depend on the internet.

#### Colors

| Name | Use | Light | Dark |
|---|---|---|---|
| `app` | Conversation area | `#EEF1EC` | `#141816` |
| `paper` | Header and passage area | `#FBFCF9` | `#1B201D` |
| `raised` | Dialogs, menus, message box, secondary buttons | `#FFFFFF` | `#242B27` |
| `border` | Dividing lines and outlines | `#D5DBD3` | `#36403A` |
| `ink` | Main text | `#1C2420` | `#E6EBE6` |
| `muted` | Secondary text | `#5A665F` | `#9DA9A1` |
| `accent` | Green: main button, links, selected tab | `#1F5C4A` | `#7CC4A8` |
| `onAccent` | Text on green | `#FFFFFF` | `#0F1D17` |
| `accentSoft` | "Your place" label, your messages, current row | `#DCEAE2` | `#24382F` |
| `away` | Amber: Set current button, bar text | `#7A4B00` | `#F0C274` |
| `awaySoft` | Amber bar | `#FBEBCB` | `#3A2E17` |
| `danger` | Red: Stop button, error text | `#A3302B` | `#F0948C` |
| `dangerSoft` | Error banners | `#F9E1DE` | `#41211F` |

These names become the Tailwind color names. The theme button is at the right end of the header.

#### Main screen

- **Header** (56 px): book menu, Sections, Library and Tasks on the left; Page's status, Study book, Help and the theme button on the right.
- **Passage area** (left, 55%): chapter heading; section and passage numbers with a green **Your place** label; then the text, in lines up to 640 px wide.
- **Passage controls**, below the text: **Back**, **Forward**, **Go to…** and the **Search this book** field on the left; the green **Next passage** button with its menu on the right.
- **Search results** float above the search field, like a menu: how many passages contain the text exactly, then the first 5 in book order. Each row shows the passage number, its chapter, and one line of text with the match in green. Your place is in soft green. Choosing a row views that passage.
- **Tabs**, below the controls: Words, Notes and History with their counts. Each word is one row: the word, its meaning, and Delete (or Retry if it couldn't be explained). **Add words** comes after the list. The Notes tab starts with a field for a new note and **Add note** (or Ctrl+Enter; Enter starts a new line). Below it, each note is one row: its text as typed, the day it was added, and Delete. On a passage you're only viewing, the field and Delete are left out.
- **Conversation area** (right, 45%): a "Discussion · Passage 45" heading, the messages, and the message box at the bottom. Page's messages are plain text on the left under a green "Page" label; yours are in soft green boxes on the right.

#### Viewing another passage

- The amber bar runs across the top of the passage area: "Viewing passage 50. Your place is 45." on the left, **Return to 45** and the amber **Set current** on the right.
- The **Your place** label disappears.
- The Words tab has no Delete buttons and says "View only. Set this passage as current to add or delete."
- Above the message box, amber text says "About passage 45, your place".

#### Buttons, dialogs and menus

- **Buttons** are about 36 px high with 8 px rounded corners. The kinds are Primary (green), Secondary (outlined), Ghost (no background), Away (amber), Danger (red) and Disabled. While a reply is in progress, a red **Stop** replaces Send.
- **Error banners** are soft red and run across the full width below the header. The Ollama one has **Try again**.
- **Deleting** a word or message asks "Delete? Yes No" in its row.
- **Dialogs** are centered over a dimmed page, with 16 px rounded corners: 460 px wide for questions, 720 px for the Library. Cancel or Close comes before the main button, which is at the right. In the Library, Remove book is at the left.
- **The Sections sheet** opens from the left, 560 px wide and full height. Rows are grouped by part, and your place is highlighted in soft green.
- **Menus, the selection menu and the message box** have 12 px rounded corners.

#### Screens

| Screen | Shows |
|---|---|
| [01 Reading at your place](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-2) | The main screen |
| [02 Viewing another passage](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-81) | The amber bar, and view-only words |
| [03 Sending while viewing](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-159) | The "Going back to current place" modal |
| [04 Reply in progress](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-246) | "Page is thinking… 34s", with Stop |
| [05 Selecting text](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-331) | The selection menu, in a Russian book |
| [06 Sections sheet](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-405) | The section list |
| [07 Library](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-530) | The book list |
| [08 Typing a command](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-634) | The command list |
| [09 Studying before Next](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-726) | Study progress, with Cancel |
| [10 Next menu](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-789) | Read several passages, or read without discussing |
| [11 History](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-878) | Confirming a delete |
| [12 Ollama isn't running](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-956) | The banner, with Try again; reading still works |
| [13 Server disconnected](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-1035) | The banner, with unavailable controls disabled |
| [14 No books yet](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-1114) | The first-run screen |
| [15 Dark theme](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-1138) | The main screen in dark colors |
| [16 Searching the book](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=37-445) | The search results above the search field |
| [17 Notes tab: adding and deleting](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=41-486) | The new-note field, and your notes with Delete |

#### Not drawn yet

Background studying, importing, end of book, a book without a file, check-in toasts, the Tasks and Help dialogs, the Add book form, the "Explaining…" word state, Go to…, the book menu, and the remove-book and "Did you mean the command?" dialogs. They follow the same style.

## Backend design

### Reusing book_buddy.py

The server imports `book_buddy` as a module. Most of it works as it is: storage, import, studying, prompts, tools, word explanations, condensing and reminders. The obstacle is that some functions print to the terminal, and command handling lives in the `__main__` block.

| Today | Change |
|---|---|
| Command handling is a long `if/elif` in `__main__` | Move into one function that both the terminal and the server call |
| `show`, `bg_notice`, `notify` and study errors print | Send through one replaceable output object: the terminal prints, the server publishes events |
| `add_words`, `find_words` print as they go and use a spinner | Report progress through the same output object |
| Lists (`list_books`, `sections`, `list_words`, `history`, ...) build text | Split into "get the data" and "format as text". The server uses the data |
| `run_model` doesn't report tool calls | Add an optional `on_tool` callback, so the UI updates when Page moves you |
| Nothing can cancel a chat request | Add cancelling (see [Stopping a reply](#stopping-a-reply)) |
| `read_line`, `_read_keys`, `wait_for_study`, spinners, colors | Terminal only; not used by the server |
| `DB_PATH` is fixed | Allow an environment variable, so tests never touch the real database |

**Rule for this refactor:** text returned by the model's tools, and `system_prompt` itself, must come out identical before and after. The prompt includes `list_books()`, so formatting changes would reach the model. Two intended changes are made separately in Phase 2, after this comparison: adding the current passage to the prompt ([decision 1](#decisions)), and making Next go to the passage after the current one ([decision 7](#decisions)).

The edits are made to the copy in `bookbuddy/`; the original in `ollama/` stays untouched as the reference. `bookbuddy/` is a Git repository (ignoring the database and `books`); its first commit has the unmodified engine, so the refactor can be undone.

### API

All under `/api`, JSON in and out.

| Method and path | Purpose |
|---|---|
| `GET /state` | Everything needed to draw the page: current book, current passage, running job, study status |
| `GET /events` | Live event stream |
| `POST /input` | Anything typed in the message box: a command or conversation |
| `POST /jobs/{id}/cancel` | Stop a reply, study step, or word explanation |
| `POST /activity` | The user began typing (see [Studying and typing](#studying-and-typing)) |
| `GET /books`, `POST /books`, `DELETE /books/{id}` | Library. Delete needs an explicit confirmation flag |
| `PATCH /books/{id}` | Status, priority, reply language |
| `POST /books/{id}/file` | Attach a file already in `books`, or by path |
| `POST /books/{id}/current` | Switch book |
| `GET /books/{id}/sections` | Section list |
| `GET /books/{id}/passages/{n}` | One passage, with its title |
| `GET /books/{id}/passages/{n}/words`, `/notes`, `/history` | Tab contents; `/history` also fills the conversation area |
| `POST /next`, `POST /move` | Read on, with or without a discussion; move to a section or passage (Set current uses this) |
| `GET /books/{id}/passages/{n}/words/find?text=` | Saved words of a passage matching a selection, in any form (built) |
| `POST /words`, `POST /words/find`, `DELETE /words/{id}` | Words on the current passage (`POST /words` is built: it saves one selected word or phrase) |
| `POST /notes`, `DELETE /notes/{id}` | Notes on the current passage |
| `DELETE /messages/{id}` | A message of the current passage |
| `GET /tasks`, `DELETE /tasks/{id}` | Reading tasks |
| `POST /study`, `DELETE /study` | Start or stop a study session |

- Buttons and typed commands call the same engine functions, so they can't behave differently.
- Quick actions answer directly. Slow ones answer at once with a job id and report through events.
- Every `GET` is read-only and never calls the model. Browsing uses only these.
- Passage numbers are 1-based in the API, as in the terminal.
- Actions on the current passage include the book and passage the browser was showing. If Page has moved you in the meantime, the server answers "409 Conflict" rather than saving under the wrong passage.

### Live events

| Event | When |
|---|---|
| `job` | A job started, is waiting, finished, failed, or was stopped |
| `token` | A piece of a reply |
| `message` | A saved message, including check-ins |
| `place` | Current book or passage changed |
| `study` | Studying started, progressed, stopped, or finished |
| `word` | A word's explanation is ready |
| `changed` | Books, sections, notes, tasks or similar need refetching |
| `notice` | A status line or error |

Engine work runs in threads, so events pass through a thread-safe queue to each open tab. After a reconnect the browser reloads `/state`, which includes the text of any reply in progress, so missed events don't matter.

### Running one job at a time

The engine keeps its state in module globals (`_chat_busy`, `_target`, `_pending_study`, `_from_command`), which assume one action at a time. The server therefore has one job slot:

- **In the slot:** chat, `/next`, moving, switching books, removing a book, word explanations, saving an import, condensing, check-ins.
- **Not in the slot:** reading, browsing, listing, notes, and deleting a word, note or message.
- A user action that arrives while another user job runs is refused as busy; the UI disables those controls and keeps your draft. If background work holds the slot, the action waits and the UI says so.
- Background studying isn't in the slot. The engine's own logic cancels it when you act.

This also keeps discussion filed correctly. The engine files a reply under the passage that's current when the reply *ends*, so moving during a 2-minute reply would misfile it.

Importing is split so it doesn't block chat for long: reading and embedding the file happen outside the slot, and only the final save takes it. An import that Page starts through a tool still runs inside that reply.

### Studying and typing

The terminal's rules carry over:

- The first keystroke in an empty message box cancels background studying or a `/study` session. The browser sends `POST /activity` then, and at most every few seconds while typing. It must also set the engine's `_last_key` and `_typed` equivalents, or the study loop won't know someone is typing.
- Scrolling, browsing and writing notes don't cancel studying, because they don't need the model.
- `/next` and `/jump` to an unstudied section study it first. Typing doesn't cancel that. The Cancel button replaces Ctrl+C.
- After `/next` studies a section, the terminal skips the opening discussion if you typed meanwhile. The UI does the same: it keeps your draft and leaves the opener out.

### Stopping a reply

This is new: the terminal has no clean way to stop a reply. Most of the wait is the model reading the prompt, when no words are arriving, so checking between words isn't enough. The connection itself has to be closed, as `study_ask` already does for studying.

- If nothing has appeared yet, your message is removed and put back in the message box.
- If part of the reply is showing, that part is kept and marked as stopped.
- Anything Page already did with a tool (such as moving your place) stays done.

### Reminders and check-ins

`background_loop` runs inside the server. Its model calls go through the job slot. Check-ins are saved as messages under the book's current passage and appear in its conversation; a toast announces one if you're viewing something else. Windows notifications still work through `win11toast`, even with no tab open. If the server isn't running, nothing is sent, as with the terminal today.

### Database

- A copy of the existing file, with the same tables. No new tables are needed for the first version.
- The engine's single connection and lock stay. All server access goes through the engine.
- The Words and History tabs query by book and passage. With about 1,000 passages and dozens of messages and words, indexes aren't needed yet.
- `add_book` reads its new id with a second query, which could pick up another thread's insert. Use `lastrowid` from the insert instead.

### One process at a time

Two copies of the engine on one database would send duplicate check-ins, study the same sections twice, and disagree about state. A lock held by whichever is running (server, terminal, or nightly job) makes the second one exit with a clear message. The lock covers `bookbuddy/` only; the original in `ollama/` doesn't have it, so don't run that after switching over.

An always-on server would then block the scheduled nightly job, so the job first asks a running server to do the work. The server condenses the chat, then studies the remaining books as ordinary study sessions, which you can interrupt. It can't simply call `nightly()`: that turns off "stop when the user types" for the whole process.

### Security

There's no login, so the server must not be reachable by others:

- Listen on `127.0.0.1` only, with no cross-origin access.
- Check the `Host` and `Origin` headers, so a web page open in another tab can't call the API.
- Show model replies as Markdown with raw HTML turned off, and don't load remote images, since book text could contain anything.
- Serve only the built UI, never the database or the `books` folder.

## Example flows

### Reading the next passage

1. You press **Next passage**. The browser calls `POST /next` and gets a job id.
2. The server runs `read_next`. A `place` event shows the new passage immediately.
3. If its section isn't studied, `study` events show progress; the server waits.
4. Unless you chose Read without discussing, the server starts `chat` with the standard opener, without the `read_next` tool so Page can't skip ahead.
5. `token` events stream the reply. A `message` event replaces it with the saved version, and the job ends.

### Saving a word

1. You select "поплёлся" and choose **Save word**. The browser sends the word, book and passage.
2. The server saves it right away, and it appears in the Words tab as "Explaining…".
3. The model explains it; a `word` event fills in the notes.
4. If that fails, the word stays, with a Retry button.

## Build phases

### Phase 0: Agree on the design

- The [decisions below](#decisions) are settled.
- Draw the main screen and the key states in Figma: [Book Buddy Web App – Phase 0 Design](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA). Drawn and approved; see [Settled design](#settled-design).

**Done when:** you approve the main screen. (Done.)

### Phase 1: Prepare the engine

- Copy the files listed in [Folder layout](#folder-layout), then make the changes in [Reusing book_buddy.py](#reusing-book_buddypy).
- Add the process lock and the database path setting (`BOOK_BUDDY_DB`).

**Done when:** the copied terminal version behaves like the original, and the prompt and tool text are identical. (Done; checked by `uv run pytest`.)

### Phase 2: Read and talk

- Server with state, events, the job slot, chat, next, and stop.
- UI with both work areas, streaming replies, browsing, Set current, and switching books.
- Add the current passage to the prompt when it isn't already there, and make Next follow the current passage.

**Done when:** you can do a full reading session in the browser. (Built and tested; waiting for your own session.)

To run it, from `bookbuddy/`:

1. Build the UI (once, and after changes to it): `cd web`, `npm install`, `npm run build`, `cd ..`
2. Start the server: `uv run python -m server`
3. Open http://localhost:8377

To try the UI without the model or your data: `uv run python tests/serve_fake.py`, then open http://localhost:8399. The tests are `uv run pytest`, and in `web/`, `npm test` and `npm run e2e` (after a build).

How Phase 2 settled some details:

- **A book you haven't started:** its first passage shows as your place, and the button says **Start reading**. It shows that first passage again with a discussion, so nothing is skipped.
- **`/jump` and Page moving you** now show the passage, in the terminal too, because Next continues after it.
- **If the model fails before any word appears**, your message comes back to the message box, as with Stop.
- **Not active yet:** Library, Tasks and Help in the header. Words, notes and history are shown; words can be saved (by selecting them in the text) and deleted, and notes added and deleted, but messages can't be deleted yet. Of the typed commands, `/next`, `/jump`, `/switch`, `/books`, `/sections` and `/tasks` work. Check-ins, importing from the UI and idle studying at startup come with Phase 4.

### Phase 3: All commands

- Words, notes, history, sections, library, tasks, language, and the command list.

**Done when:** every row in the [feature map](#feature-map) works.

### Phase 4: Background work

- Idle studying, study sessions, check-ins, importing, and the nightly hand-off.
- Switch over: stop the terminal version and the server, copy `book_buddy.db` again along with any new files in `books/`, point the nightly job at `bookbuddy/`, and stop using the original in `ollama/`. This replaces the development database, so test data is lost.

**Done when:** the server has replaced the terminal for daily use.

### Phase 5: Polish

- Themes, keyboard use, accessibility, error states, one start command, and an updated copy of [book_buddy.md](../ollama/book_buddy.md).

**Done when:** you've used it for a week without needing the terminal version.

## Testing

| What | How |
|---|---|
| Engine refactor | Compare prompts, tool text and command output before and after, on a copy of the database |
| Server | `pytest` with a temporary database and a fake Ollama: every command, conflicts, busy, cancelling, reconnecting |
| Current passage | After Next, jump, Set current, or Page moving you, the prompt contains its text exactly once; viewing another passage leaves the prompt and your place unchanged |
| Browsing | With the fake Ollama: visiting studied and unstudied passages makes no requests, changes nothing in the database, leaves the prompt the same (apart from the time), and doesn't disturb a running reply or study step |
| Viewed passage | Text, words, notes, history and conversation all belong to it; reopening the app shows the current passage; after Set current on 50, Next shows 51; sending while viewing another passage asks first, and Cancel sends nothing and keeps the draft |
| Misfiling | Move, switch or delete while a slow fake reply is running |
| UI | Vitest for components; Playwright for the main flows against the fake Ollama |
| Real model | A short manual checklist per phase, with the English and the Russian book |

Automated tests never use the real `book_buddy.db`.

## Risks

| Risk | Plan |
|---|---|
| The refactor changes what the model sees | Before-and-after comparison (Phase 1) |
| Engine globals misbehave with web requests | One job slot, one worker |
| Closing the connection doesn't stop Ollama promptly while it reads a prompt | Tested: the app is free at once; Ollama finishes the chunk it's reading, so a short request right after a stop started about 5 seconds later than usual |
| Long waits feel worse in a UI | Timer, streaming, and reading and browsing that stay usable throughout |
| A library doesn't support Python 3.14 yet | Check when adding FastAPI and Uvicorn, at the start of Phase 2 |
| Data loss during development | Backups and a separate development database; the original in `ollama/` is untouched |

## Decisions

All of these are settled.

1. **Page always sees your current passage.** Its text is added to the prompt when it isn't already there. Today it's missing after a jump or "go to passage", because the prompt contains only the two passages *before* your reading position.
2. **Browsing is separate from your place and never involves the model.** Viewing another passage changes what's on screen, but not your place or what Page gets. The **Set current** button makes the passage on screen your current one (see [Current passage and browsing](#current-passage-and-browsing)).
3. **The conversation area shows the viewed passage's discussion**, not one continuous conversation. The History tab shows the same messages, with delete buttons.
4. **Next starts a discussion by default.** The Next menu has a "Read without discussing" choice.
5. **The terminal version is kept**, at least until Phase 5. The unmodified original in `ollama/` is also the reference for testing.
6. **The UI is written in TypeScript.**
7. **Setting or jumping to passage 50 puts your place at 50**, shows 50, and puts its text in the prompt. Next then shows 51. (Today the engine would show 50 again.)
8. **A message sent while viewing another passage is about the current passage.** A modal ("Going back to current place: passage 45") asks first. Confirming returns you there and sends the message; cancelling keeps your view and your draft.

## Interaction with LLM models

What the models see, as of Phase 2. The current passage's text is always in Page's prompt, exactly once, however you got there. This was checked on a copy of the database, in both books with a file: as opened, after Set current, after Next (one and three passages), moving back, a section jump, and at the first and last passage.

### Messages to Page

Each request to the chat model (`qwen3:30b-instruct`) has three parts. The model's own template decides where the tool descriptions go.

#### System prompt

About 24,000 characters for the English book and 21,000 for the Russian one when measured. Empty items are left out.

| # | Content |
|---|---|
| 1 | Page's persona and rules |
| 2 | Current date and time |
| 3 | Your reader profile |
| 4 | Reading list: every book, with status, place and study progress |
| 5 | Reading tasks and check-in settings |
| 6 | Current book's title and author |
| 7 | Reader's guide to the book |
| 8 | Study notes on up to 4 sections you most recently finished |
| 9 | Study notes on the section you're in |
| 10 | Summary of your past discussions of this book |
| 11 | Up to 12 earlier messages about this section that aren't in the recent messages |
| 12 | "Planned next", and threads left open from the last condensed day |
| 13 | Your own note on your position, if any |
| 14 | **The two passages before your reading position** |
| 15 | **The current passage**, if it isn't already in item 14 |
| 16 | Reply-language rule, unless the book and the replies are both English |

#### Tool descriptions

20 tools, about 10,000 characters. Next leaves out `read_next`, so Page can't skip ahead.

#### Recent messages

Up to 30 recent messages that aren't condensed yet, **from all books**, ending with the one you just sent. If Page uses a tool, its call and result are added, and the model is called again.

### Where the current passage appears

- **After Next to passage 51:** item 14 holds passages 50 and 51, so 51 is included there and item 15 is left out.
- **After Set current on 50:** item 14 holds 48 and 49, and item 15 adds 50.

### What is never included

A passage you're only viewing, your saved words, and your own notes on passages. (A passage near your place can still be included, as item 14 describes.)

### Other model requests

| Request | What the model gets |
|---|---|
| Check-ins | The same system prompt, for the book concerned, with 10 recent messages and no tools |
| Studying, word explanations, condensing | Their own short prompts. A word explanation includes the passage only if the word occurs in it |
| Book search, importing | Text for the embedding model (`bge-m3`), not the chat model. Books embedded with the earlier `nomic-embed-text` re-index themselves on their first search |

Browsing makes no model requests at all (see [Current passage and browsing](#current-passage-and-browsing)).

### Selecting text

Selecting a word or phrase in the passage involves the model only if you choose **Save word**.

#### Looking it up

As soon as you select, the browser cleans the selection (commas, and quotes or punctuation around it, are removed; more than 6 words or 80 characters shows nothing) and asks the server `GET /books/{id}/passages/{n}/words/find`. The server matches it against the words saved under that passage:

1. The same spelling, ignoring case and treating ё as е.
2. If none, another form of the same word: the dictionary forms that pymorphy3, a Russian dictionary on this PC, gives for each word, plus the form saved at the start of a word's notes, such as "(light, verb)".

This only reads. No request goes to Ollama, nothing is saved, and Page's prompt, your place and any reply or studying under way stay as they are. A match is shown from the saved notes.

#### Saving it

**Save word** sends `POST /words` with the word and the passage the browser shows as your place. The server refuses if your place has changed since, or if Page is busy. Otherwise it runs the engine's `add_words`, as `/addwords` does, in the one job slot:

1. The word is saved under the current passage, without notes, so it isn't lost if the next steps fail or are stopped.
2. Background studying is interrupted, so the model is free.
3. **The explanation request:** a one-off request to the chat model (`qwen3:30b-instruct`), with no system prompt, tools or chat history, at temperature 0 and with thinking off. It has:
   - the word and the book's language
   - for a Russian word the dictionary can only read as a verb, a hint naming the verb
   - **the current passage's text, only if the word occurs in it** in roughly the same form; otherwise the model tends to invent a link to the passage
   - a request for JSON: the word's language, dictionary form, part of speech, whether it's a verb, and an English explanation of 1–3 sentences
4. **For a verb, the conjugation:** for a Russian verb the dictionary knows, the dictionary writes it, with no model request. Otherwise a second request asks the model for the conjugation, which is then marked "written by the model, may be wrong" (except in English).
5. The notes, such as "(поплестись, verb) …" followed by the conjugation, are saved with the word.

The browser hears about each step: the word appears in the Words tab, "Explaining <word>" shows in the header, and the notes appear when they're saved. **Stop** closes the connection to Ollama, and the word stays without notes.

The explanation doesn't become part of the conversation, and saved words never go into Page's prompt (see [What is never included](#what-is-never-included)). Page learns of the word only if you mention it.

### Known limits

- **If Page moves you while replying,** the system prompt isn't rebuilt until your next message. `read_next` returns the new text to Page; `go_to` returns only a confirmation.
- **Item 9 can be one section ahead.** It follows the *next* passage, so on a section's last passage it gives the next section's notes. The original does this too.
- **Item 14's label can be wrong.** After Set current on 50, it says you "just read" 48 and 49, even if you skipped them.
- **Replies about the English book can come out in Russian.** Item 16 is left out for it, and recent messages from a Russian book are the likely cause. The original has the same gap.
