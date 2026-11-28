import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

const REPLY = 'Second paragraph, about it.'
const fake = async (r: APIRequestContext, body: object) => (await r.post('/fake', { data: body })).json()
const box = (p: Page) => p.getByRole('textbox', { name: 'Message Page' })
const messages = (p: Page) => p.getByLabel('Messages')
const button = (p: Page, name: string) => p.getByRole('button', { name, exact: true })
const text = (p: Page, n: number) => p.getByText(`Passage number ${n} begins here.`)
const idle = (p: Page) => expect(p.getByText('Page: idle')).toBeVisible()
const isPlace = async (p: Page, n: number) => {
  await expect(text(p, n)).toBeVisible()
  await expect(p.getByText('Your place', { exact: true })).toBeVisible()
  await expect(p.getByRole('heading', { name: /Discussion/ })).toContainText(`Passage ${n}`)
}
const goTo = async (p: Page, n: number) => {
  await button(p, 'Go to…').click()
  await p.getByLabel(/View passage/).fill(String(n))
  await button(p, 'View').click()
  await expect(text(p, n)).toBeVisible()
}

test.beforeEach(async ({ page, request }) => {
  for (;;) {
    const { job } = await (await request.get('/api/state')).json()
    if (!job) break
    await request.post(`/api/jobs/${job.id}/cancel`)
    await new Promise((r) => setTimeout(r, 200))
  }
  await fake(request, { reset: true })
  page.on('pageerror', (e) => {
    throw e
  })
  await page.goto('/')
  await isPlace(page, 3)
})

test('opens at your place, with its words, notes and discussion', async ({ page }) => {
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Part I › Chapter 1')
  await expect(page.getByRole('heading', { level: 2, name: 'Lighting the lamp' })).toBeVisible() // its section's label
  await expect(page.getByText('Section 2/5 · Passage 3/7')).toBeVisible()
  await expect(page.getByRole('tab', { name: 'Words 2' })).toBeVisible()
  await expect(page.getByText('(light, verb) To start burning.')).toBeVisible()
  await page.getByRole('tab', { name: 'Notes 1' }).click()
  await expect(page.getByText('My note')).toBeVisible()
  await expect(messages(page)).toContainText('An old thought.')
  await expect(messages(page)).toContainText('check-in')
})

test('adding a note, then deleting it (and only on your place)', async ({ page }) => {
  await page.getByRole('tab', { name: 'Notes 1' }).click()
  const field = page.getByRole('textbox', { name: 'New note' })
  await field.fill('Her witness')
  await field.press('Enter') // a new line, not Add
  await field.pressSequentially('is the lamp')
  await field.press('Control+Enter')
  await expect(field).toHaveValue('')
  await expect(page.getByRole('tab', { name: 'Notes 2' })).toBeVisible()
  await expect(page.getByText('Her witness\nis the lamp')).toBeVisible()
  await button(page, 'Back').click() // viewing passage 2: read only
  await expect(field).toBeHidden()
  await button(page, 'Return to 3').click()
  await page.getByRole('button', { name: /^Delete note “Her witness/ }).click()
  await button(page, 'Yes').click()
  await expect(page.getByRole('tab', { name: 'Notes 1' })).toBeVisible()
  await expect(page.getByText('Her witness')).toBeHidden()
})

test('a full session: talk, read on, talk', async ({ page, request }) => {
  await fake(request, { word_delay: 0.15 })
  await box(page).fill('What a lamp')
  await box(page).press('Enter')
  await expect(box(page)).toHaveValue('')
  await expect(messages(page).getByText('What a lamp')).toHaveCount(1)
  await expect(button(page, 'Stop')).toBeVisible()
  await expect(messages(page)).toContainText('Reply to') // streams in
  await expect(button(page, 'Next passage')).toBeDisabled()
  await expect(messages(page)).toContainText(REPLY)
  await idle(page)
  await expect(messages(page).getByText(REPLY)).toHaveCount(1)
  await expect(messages(page).getByText('What a lamp')).toHaveCount(1)

  await fake(request, { word_delay: 0, study_delay: 1.5 })
  await button(page, 'Next passage').click()
  await expect(page.getByText(/Studying section 3.*\ds/)).toBeVisible()
  await isPlace(page, 4) // shown at once, before studying ends
  await expect(messages(page)).toContainText('(read the next passage)')
  await expect(messages(page)).toContainText(REPLY)
  await idle(page)
  await expect(messages(page).getByText(REPLY)).toHaveCount(1)
})

test('browsing changes only what is shown', async ({ page, request }) => {
  const before = await fake(request, {})
  const sent: string[] = []
  page.on('request', (r) => r.method() !== 'GET' && sent.push(r.url()))
  await button(page, 'Forward').click()
  await expect(text(page, 4)).toBeVisible()
  await expect(page.getByText('Viewing passage 4. Your place is 3.')).toBeVisible()
  await expect(page.getByText('Your place', { exact: true })).toBeHidden()
  await expect(page.getByRole('tab', { name: 'Words 0' })).toBeVisible()
  await expect(messages(page)).not.toContainText('An old thought.')
  await expect(page.getByText('About passage 3, your place')).toBeVisible()
  await goTo(page, 7)
  await expect(button(page, 'Forward')).toBeDisabled()
  await button(page, 'Back').click()
  await expect(text(page, 6)).toBeVisible()
  expect(sent).toEqual([])
  expect(await fake(request, {})).toEqual(before)
  await button(page, 'Return to 3').click()
  await isPlace(page, 3)
  await goTo(page, 6)
  await page.reload()
  await isPlace(page, 3) // viewing isn't remembered
})

test('searching the book finds passages, and views one', async ({ page, request }) => {
  const before = await fake(request, {})
  const sent: string[] = []
  page.on('request', (r) => r.method() !== 'GET' && sent.push(r.url()))
  const search = page.getByRole('combobox', { name: 'Search this book' })
  await search.fill('lit the lamp')
  await expect(page.getByText('7 passages contain “lit the lamp”. Showing the first 5.')).toBeVisible()
  const rows = page.getByRole('option')
  await expect(rows).toHaveCount(5)
  await expect(rows.nth(2)).toContainText('Passage 3 (your place)')
  await expect(rows.nth(0)).toContainText('…wiped the glass with her sleeve, and lit the lamp. It caught slowly')
  await search.fill('Lit the lamp') // exactly: the same case
  await expect(page.getByText('No passage contains “Lit the lamp”.')).toBeVisible()
  await search.fill('Passage number 6 begins')
  await expect(rows).toHaveCount(1)
  await search.press('Enter')
  await expect(text(page, 6)).toBeVisible()
  await expect(page.getByText('Viewing passage 6. Your place is 3.')).toBeVisible()
  await expect(page.getByRole('listbox')).toBeHidden()
  expect(sent).toEqual([])
  expect(await fake(request, {})).toEqual(before) // only reads; no model
})

test('Set current moves your place, and Next follows it', async ({ page, request }) => {
  await fake(request, { study_delay: 1 })
  await goTo(page, 5)
  await button(page, 'Set current').click()
  await expect(page.getByText(/Viewing passage/)).toBeHidden()
  await isPlace(page, 5)
  await expect(page.getByText(/Studying section 3 /)).toBeVisible()
  await idle(page)
  await expect(messages(page)).not.toContainText(REPLY) // no discussion by itself
  await fake(request, { study_delay: 0 })
  await goTo(page, 1)
  await button(page, 'More ways to read on').click()
  await page.getByRole('menuitem', { name: 'Read without discussing' }).click()
  await isPlace(page, 6)
  await idle(page)
  await expect(messages(page)).not.toContainText(REPLY)
})

test('next 2 passages shows both, the last one current', async ({ page }) => {
  await button(page, 'More ways to read on').click()
  await page.getByRole('menuitem', { name: 'Next 2 passages' }).click()
  await isPlace(page, 5)
  await expect(text(page, 4)).toBeVisible()
  await idle(page)
})

test('sending while viewing another passage asks first', async ({ page, request }) => {
  await goTo(page, 5)
  await box(page).fill('My thought')
  await box(page).press('Enter')
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toContainText('Going back to current place: passage 3')
  const before = await fake(request, {})
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(box(page)).toHaveValue('My thought')
  await expect(text(page, 5)).toBeVisible()
  expect(await fake(request, {})).toEqual(before)
  await button(page, 'Send').click()
  await button(page, 'Go back and send').click()
  await isPlace(page, 3)
  await expect(messages(page)).toContainText('My thought')
  await expect(messages(page)).toContainText(REPLY)
  await expect(box(page)).toHaveValue('')
})

test('a reply that arrives while viewing elsewhere is filed at your place', async ({ page, request }) => {
  await fake(request, { word_delay: 0.2 })
  await box(page).fill('Slow one')
  await box(page).press('Enter')
  await expect(messages(page)).toContainText('Reply to')
  await goTo(page, 5)
  await expect(messages(page)).not.toContainText('Slow one')
  await expect(button(page, 'Set current')).toBeDisabled()
  await expect(page.getByText('Page’s reply is ready there.')).toBeVisible()
  await button(page, 'Return to 3').click()
  await expect(messages(page).getByText(REPLY)).toHaveCount(1)
})

test('Stop before the first word gives the message back', async ({ page, request }) => {
  await fake(request, { delay: 30 })
  await box(page).fill('Never mind')
  await box(page).press('Enter')
  await expect(page.getByText(/Page is thinking… [1-9]s/)).toBeVisible()
  await button(page, 'Stop').click()
  await expect(box(page)).toHaveValue('Never mind')
  await idle(page)
  await expect(messages(page)).not.toContainText('Never mind')
})

test('Stop in the middle keeps what had appeared', async ({ page, request }) => {
  await fake(request, { hang_after: 3 })
  await box(page).fill('Tell me')
  await box(page).press('Enter')
  await expect(messages(page)).toContainText('Reply to a')
  await button(page, 'Stop').click()
  await expect(messages(page)).toContainText('(stopped)')
  await expect(messages(page)).toContainText('Tell me')
  await expect(box(page)).toHaveValue('')
})

test('cancel studying', async ({ page, request }) => {
  await fake(request, { study_delay: 30 })
  await button(page, 'Next passage').click()
  await button(page, 'Cancel').click()
  await idle(page)
  await isPlace(page, 4)
  await expect(messages(page)).not.toContainText(REPLY)
})

test('typing while a section is studied keeps the draft and skips the opener', async ({ page, request }) => {
  await fake(request, { study_delay: 2 })
  await button(page, 'Next passage').click()
  await expect(page.getByText(/Studying section 3 /)).toBeVisible()
  await box(page).fill('I was typing')
  await expect(button(page, 'Send')).toBeDisabled()
  await idle(page)
  await expect(box(page)).toHaveValue('I was typing')
  await expect(messages(page)).not.toContainText(REPLY)
  await expect(button(page, 'Send')).toBeEnabled()
})

test('a refresh in the middle of a reply loses nothing', async ({ page, request }) => {
  await fake(request, { word_delay: 0.4 })
  await box(page).fill('Keep going')
  await box(page).press('Enter')
  await expect(messages(page)).toContainText('Reply to')
  await box(page).fill('my draft')
  await page.reload()
  await expect(messages(page)).toContainText('Reply to')
  await expect(messages(page).getByText('Keep going')).toHaveCount(1)
  await expect(box(page)).toHaveValue('my draft')
  await expect(messages(page).getByText(REPLY)).toHaveCount(1)
  await idle(page)
})

test('Page moving you changes what is shown', async ({ page }) => {
  await goTo(page, 5)
  await page.keyboard.press('Escape')
  await button(page, 'Return to 3').click()
  await box(page).fill('TOOL go_to {"passage": 2}')
  await box(page).press('Enter')
  await isPlace(page, 2)
  await expect(messages(page)).toContainText('Reply to a tool message.')
})

test('switching books', async ({ page }) => {
  await button(page, 'The Lamp').click()
  await page.getByRole('menuitemradio', { name: /Маяк/ }).click()
  await expect(page.getByText('Он поплёлся домой 0.')).toBeVisible()
  await expect(button(page, 'Start reading')).toBeVisible()
  await idle(page)
  await button(page, 'Маяк').click()
  await page.getByRole('menuitemradio', { name: /Paper Book/ }).click()
  await expect(page.getByText('You’re at: ch. 4')).toBeVisible()
  await idle(page)
  await box(page).fill('On paper')
  await box(page).press('Enter')
  await expect(messages(page)).toContainText(REPLY)
})

test('two tabs stay together', async ({ page, context }) => {
  const other = await context.newPage()
  await other.goto('/')
  await isPlace(other, 3)
  await box(page).fill('From one tab')
  await box(page).press('Enter')
  await expect(messages(other)).toContainText('From one tab')
  await expect(messages(other).getByText(REPLY)).toHaveCount(1)
})

test('errors: a failing model, and commands', async ({ page, request }) => {
  await fake(request, { fail: true })
  await box(page).fill('Hello?')
  await box(page).press('Enter')
  await expect(page.getByRole('alert')).toContainText('fake failure')
  await expect(box(page)).toHaveValue('Hello?')
  await box(page).fill('/nope')
  await box(page).press('Enter')
  await expect(page.getByRole('alert').filter({ hasText: 'Command not found: /nope.' })).toBeVisible()
  await box(page).fill('/jump 1')
  await box(page).press('Enter')
  await isPlace(page, 1)
})

test('losing the server', async ({ page }) => {
  await page.route('**/api/events', (r) => r.abort())
  await page.reload()
  await expect(page.getByText('Lost connection to Book Buddy.')).toBeVisible()
  await expect(button(page, 'Next passage')).toBeDisabled()
  await page.unroute('**/api/events')
  await button(page, 'Reconnect now').click()
  await expect(page.getByText('Lost connection')).toBeHidden()
  await expect(button(page, 'Next passage')).toBeEnabled()
})

test('a page reply cannot load anything from elsewhere', async ({ page }) => {
  const outside: string[] = []
  page.on(
    'request',
    (r) => !r.url().startsWith('http://localhost:8399') && !r.url().startsWith('data:') && outside.push(r.url()),
  )
  await page.reload()
  await isPlace(page, 3)
  expect(outside).toEqual([])
})

test('theme and split are remembered', async ({ page }) => {
  await button(page, 'Use the dark theme').click()
  const separator = page.getByRole('separator', { name: 'Resize the two areas' })
  await separator.focus()
  await page.keyboard.press('ArrowLeft')
  const width = async () => Math.round((await page.getByLabel('Passage', { exact: true }).boundingBox())!.width)
  await page.waitForTimeout(400)
  const w = await width()
  await page.reload()
  await isPlace(page, 3)
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe('dark')
  expect(Math.abs((await width()) - w)).toBeLessThan(3)
})

/** Select a word in the passage text, as a reader would with the mouse. */
const select = async (p: Page, word: string) => {
  await p.evaluate((w) => {
    const area = document.querySelector('[aria-label="Passage text"]')!
    const walker = document.createTreeWalker(area, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const i = n.textContent!.indexOf(w)
      if (i < 0) continue
      const range = document.createRange()
      range.setStart(n, i)
      range.setEnd(n, i + w.length)
      getSelection()!.removeAllRanges()
      getSelection()!.addRange(range)
      n.parentElement!.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
      return
    }
    throw new Error(`No "${w}" in the passage`)
  }, word)
}

test('selecting a saved word shows it; selecting another offers to save it', async ({ page, request }) => {
  await fake(request, { delay: 1 })
  await select(page, 'lit')
  const entry = page.getByRole('tooltip')
  await expect(entry).toContainText('(light, verb) To start burning.')
  await expect(entry).toContainText('Conjugation: x')
  await page.keyboard.press('Escape')
  await expect(entry).toBeHidden()

  await select(page, 'wick')
  await expect(button(page, 'Save word')).toBeVisible()
  await button(page, 'Cancel').click()
  await expect(button(page, 'Save word')).toBeHidden()
  await expect(page.getByRole('tab', { name: 'Words 2' })).toBeVisible()

  await select(page, 'wick')
  await button(page, 'Save word').click()
  await expect(page.getByRole('tab', { name: 'Words 3' })).toBeVisible()
  await expect(page.getByText('Explaining…')).toBeVisible()
  await expect(page.getByText('Explaining wick')).toBeVisible() // the header
  await expect(page.getByText('(word, verb) Fake explanation.')).toBeVisible()
  await idle(page)
  await select(page, 'wick')
  await expect(page.getByRole('tooltip')).toContainText('(word, verb) Fake explanation.')
  await page.keyboard.press('Escape')

  await goTo(page, 4) // only your place can take new words
  await select(page, 'oil')
  await expect(button(page, 'Save word')).toBeDisabled()
  await expect(page.getByText('View only. Set this passage as current to save words.')).toBeVisible()
})

test('a long selection is left alone', async ({ page }) => {
  await select(page, 'She trimmed the wick, wiped the glass with her sleeve')
  await page.waitForTimeout(300)
  await expect(button(page, 'Save word')).toBeHidden()
})

test('the tabs can be resized and hidden, and stay that way', async ({ page }) => {
  const tabs = () => page.getByRole('tabpanel')
  const height = async () => Math.round((await tabs().locator('..').boundingBox())!.height)
  const before = await height()
  const separator = page.getByRole('separator', { name: 'Resize the passage and its tabs' })
  const box = (await separator.boundingBox())!
  await page.mouse.move(box.x + 100, box.y)
  await page.mouse.down()
  await page.mouse.move(box.x + 100, box.y - 150, { steps: 5 })
  await page.mouse.up()
  await page.waitForTimeout(400)
  const taller = await height()
  expect(taller).toBeGreaterThan(before + 100)
  await expect(text(page, 3)).toBeVisible()
  await page.reload()
  await isPlace(page, 3)
  expect(Math.abs((await height()) - taller)).toBeLessThan(3)

  await button(page, 'Hide').click()
  await expect(tabs()).toBeHidden()
  await page.reload()
  await isPlace(page, 3)
  await expect(tabs()).toBeHidden()
  await page.getByRole('tab', { name: 'Notes 1' }).click() // a tab shows them again, at their size
  await expect(page.getByText('My note')).toBeVisible()
  expect(Math.abs((await height()) - taller)).toBeLessThan(3)
})

test('Japanese: saved words first; else save as a phrase, or check words to save', async ({ page }) => {
  const words = page.getByLabel('Words in the selection')
  await select(page, '見上げた')
  await expect(button(page, 'Save as phrase')).toBeEnabled()
  await button(page, 'Save as words').click()
  await expect(words.getByText('見上げ', { exact: true })).toBeVisible()
  await expect(words).toContainText('見上げる (みあげる) · verb')
  await expect(button(page, 'Confirm')).toBeDisabled() // nothing starts checked
  await words.getByRole('checkbox').first().check()
  await button(page, 'Confirm').click()
  await expect(page.getByRole('tab', { name: 'Words 3' })).toBeVisible()
  await expect(page.getByText("(みあげる, verb) to look up at; to raise one's eyes")).toBeVisible()
  await idle(page)

  await select(page, '灯台を見上げた') // found by its words, in another form
  await expect(page.getByRole('tooltip')).toContainText('見上げる')
  await expect(page.getByRole('tooltip')).toContainText('In this passage: Fake context.')
  await page.keyboard.press('Escape')

  await select(page, '猫の手も借りたい')
  await button(page, 'Save as phrase').click()
  await expect(page.getByText('(phrase) extremely busy; wanting even the help of a cat')).toBeVisible()
  await idle(page)
  await select(page, '猫の手も借りたい')
  await expect(page.getByRole('tooltip')).toContainText('(phrase) extremely busy')
  await page.keyboard.press('Escape')

  await select(page, '灯台守の娘は猫の手も借りたいほど忙しかった') // longer than a phrase can be
  await expect(button(page, 'Save as phrase')).toBeDisabled()
  await expect(button(page, 'Save as words')).toBeEnabled()
})

test('the Library: switch books, import a Japanese book, add a paper book', async ({ page }) => {
  const library = page.getByRole('dialog')
  await button(page, 'Library').click()
  await expect(library.getByRole('button', { name: /The Lamp/ })).toHaveAttribute('aria-current', 'true')
  await expect(library.getByRole('button', { name: /Paper Book/ })).toContainText('paper book · ch. 4')
  await library.getByRole('button', { name: /Маяк/ }).click()
  await expect(library).toBeHidden()
  await expect(button(page, 'Маяк')).toBeVisible()

  await button(page, 'Library').click()
  await button(page, 'Add book').click()
  await page.getByLabel('File').selectOption('tomoshibi.txt')
  await expect(page.getByLabel('Title')).toHaveValue('tomoshibi') // from the file name
  await page.getByLabel('Title').fill('灯台守の娘')
  await button(page, 'Import book').click()
  await expect(library).toBeHidden()
  await expect(messages(page)).toContainText('Added “灯台守の娘”')
  await expect(button(page, '灯台守の娘')).toBeVisible() // now the current book
  await button(page, 'Start reading').click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('第一章')
  await expect(page.getByText(/^マラは油の缶を腰に抱え、灯台の階段を/)).toBeVisible() // no ruby, no markup
  await idle(page)

  await button(page, 'Library').click()
  await button(page, 'Add book').click()
  await page.getByLabel('Title').fill('Salt Roads')
  await page.getByLabel('Start reading it now').uncheck()
  await button(page, 'Add book').click()
  await expect(library).toBeHidden()
  await button(page, 'Library').click()
  await expect(library.getByRole('button', { name: /Salt Roads/ })).toContainText('paper book')
  await expect(library.getByRole('button', { name: /灯台守の娘/ })).toHaveAttribute('aria-current', 'true')
})
