# Japanese processing

Can Book Buddy read and discuss a Japanese book, and save Japanese words, as well as it does a Russian one? This note records a test with the real model, what breaks for Japanese, and the requirements for Japanese word entries. It also records a comparison of two embedding models for searching books by meaning, which led to switching the app to `bge-m3`. Apart from that switch, nothing in the repo was changed.

## Contents

- [1. Summary](#1-summary)
- [2. How it was tested](#2-how-it-was-tested)
- [3. Test results](#3-test-results)
  - [3.1 Reading and discussing](#31-reading-and-discussing)
  - [3.2 Study notes](#32-study-notes)
  - [3.3 Saving words](#33-saving-words)
  - [3.4 Looking up words](#34-looking-up-words)
  - [3.5 Speed](#35-speed)
- [4. What breaks for Japanese](#4-what-breaks-for-japanese)
  - [4.1 Importing fails](#41-importing-fails)
  - [4.2 The language is detected as English](#42-the-language-is-detected-as-english)
  - [4.3 Chapter headings aren't recognized](#43-chapter-headings-arent-recognized)
  - [4.4 Shift_JIS files and Aozora Bunko markup](#44-shift_jis-files-and-aozora-bunko-markup)
  - [4.5 Smaller issues in the browser](#45-smaller-issues-in-the-browser)
- [5. Search: nomic-embed-text and bge-m3](#5-search-nomic-embed-text-and-bge-m3)
  - [5.1 What was compared](#51-what-was-compared)
  - [5.2 How search was tested](#52-how-search-was-tested)
  - [5.3 Search results](#53-search-results)
  - [5.4 What the search results mean](#54-what-the-search-results-mean)
  - [5.5 Costs of bge-m3](#55-costs-of-bge-m3)
  - [5.6 The switch](#56-the-switch)
- [6. Requirements for Japanese word entries](#6-requirements-for-japanese-word-entries)
  - [6.1 Selecting text: phrase first, then words](#61-selecting-text-phrase-first-then-words)
    - [6.1.1 What's saved](#611-whats-saved)
  - [6.2 Saving a selection: as a phrase, or as words](#62-saving-a-selection-as-a-phrase-or-as-words)
  - [6.3 Furigana for words](#63-furigana-for-words)
  - [6.4 No conjugation for verbs](#64-no-conjugation-for-verbs)
  - [6.5 The two dictionary libraries](#65-the-two-dictionary-libraries)
    - [6.5.1 Installing them](#651-installing-them)
    - [6.5.2 SudachiPy: splits the text into words](#652-sudachipy-splits-the-text-into-words)
    - [6.5.3 jamdict: looks words up in JMdict](#653-jamdict-looks-words-up-in-jmdict)
    - [6.5.4 How they work together](#654-how-they-work-together)
- [7. Implementation](#7-implementation)
  - [7.1 What you see when you select Japanese text](#71-what-you-see-when-you-select-japanese-text)
  - [7.2 How it's built](#72-how-its-built)
  - [7.3 Testing with the real model](#73-testing-with-the-real-model)
  - [7.4 Not done](#74-not-done)
  - [7.5 Before using it](#75-before-using-it)
  - [7.6 Importing books from the Library](#76-importing-books-from-the-library)
    - [7.6.1 The Library](#761-the-library)
    - [7.6.2 Importing in the background](#762-importing-in-the-background)
    - [7.6.3 Japanese books](#763-japanese-books)
    - [7.6.4 Where the code is](#764-where-the-code-is)
    - [7.6.5 A real import: 坊っちゃん](#765-a-real-import-坊っちゃん)
    - [7.6.6 Not covered](#766-not-covered)
    - [7.6.7 Trying it](#767-trying-it)
  - [7.7 A Japanese PDF: 容疑者Ｘの献身](#77-a-japanese-pdf-容疑者ｘの献身)
    - [7.7.1 What already worked](#771-what-already-worked)
    - [7.7.2 What was fixed](#772-what-was-fixed)
    - [7.7.3 The result](#773-the-result)
    - [7.7.4 Importing it](#774-importing-it)
- [8. Bug fixes](#8-bug-fixes)
  - [8.1 A Japanese book got a Russian reply, copied from another book](#81-a-japanese-book-got-a-russian-reply-copied-from-another-book)
    - [8.1.1 What happened](#811-what-happened)
    - [8.1.2 The causes](#812-the-causes)
    - [8.1.3 The fixes](#813-the-fixes)
    - [8.1.4 Checked with the real model](#814-checked-with-the-real-model)
    - [8.1.5 What's still in the database](#815-whats-still-in-the-database)

## 1. Summary

- **The model handles Japanese about as well as Russian.** `qwen3:30b-instruct` discussed the text in natural Japanese, quoted it accurately, and explained words and idioms correctly.
- **Book Buddy itself doesn't support a Japanese book yet.** The importer refuses it, because the engine counts words by spaces. The language is also detected as English, and chapter headings aren't recognized.
- **Saving words mostly works.** Explanations were good, but they often lack the passage as context.
- **Japanese word entries need changes.** The reader saves a selection either as one phrase, or as the words a morphological analyzer finds in it, checked one by one. A word's entry includes its furigana, a phrase's doesn't, and verbs get no conjugation (see [Requirements](#6-requirements-for-japanese-word-entries)).
- **Search by meaning needed a better embedding model.** `nomic-embed-text` found the right passage in the top 3 for only 40% of Japanese questions and 14% of Russian ones. `bge-m3` found it for 89% and 96%, and did at least as well in English (90% against 80%). The app now uses `bge-m3`.

## 2. How it was tested

- **Database:** a throwaway one. The real `book_buddy.db` and the `books` folder weren't touched.
- **Book:** a short original Japanese story written for the test, 灯台守の娘. It has two chapters (第一章, 第二章), about 1,050 characters, with dialogue in 「」 and the idiom 猫の手も借りたい.
- **Without the model:** the engine's own functions were checked on the story: splitting, language detection, heading detection and word matching.
- **Workaround for the importer:** the importer refuses the book, so the test script put the passages into the database itself, the way a Japanese-aware importer would. It made 4 passages of about 180–340 characters, split chapters at 第…章, and set the book's language to Japanese.
- **With the model:** after that, everything ran through the normal engine with the real models (`qwen3:30b-instruct`, and `nomic-embed-text` for search):
  1. studying both sections
  2. Next with its discussion, twice
  3. a question in Japanese, and one in English
  4. saving four words, each from the passage it appears in, as when selecting it in the browser

## 3. Test results

### 3.1 Reading and discussing

- After Next, Page opened the discussion in natural Japanese. It quoted the text accurately, for example 「まるで必要とされることを恨んでいるかのようだった」, and ended with a good question for the reader.
- A question in Japanese (マラはどうしてトマスに何も答えなかったのでしょう？) got a thoughtful answer that drew on the text.
- A question in English got an answer in Japanese. A Russian book behaves the same way, because the language rule tells Page to reply in the book's language.
- That English question asked about the cat idiom, which comes in the next passage. Page said it isn't in the text. That's correct, since Page only sees what you've read so far.

### 3.2 Study notes

- The notes were in English with verbatim Japanese quotes, as for Russian.
- The section labels were in Japanese: 灯台の夜の静けさ and 夜の救助の光.
- One misreading: the notes called Tomas "her father". The story never says what Tomas is to Mara. The mistake leaked into a later discussion (無表情な父親の顔). This kind of error isn't specific to Japanese.
- The notes also spelled Mara as "Maara" once.

### 3.3 Saving words

| Word | Passage given to the model | Result |
|---|---|---|
| 灯台 | Yes | Good: "(noun) A lighthouse…", plus what it means in the passage |
| 猫の手も借りたい | Yes | Good: explained as an idiom ("so busy that even a cat's hand would be welcome"), and in context |
| 照れくさそう | Yes | Good: meaning, reading (terekusasō), and context |
| 見上げた | No | The meaning and dictionary form (見上げる) are right. It also got a conjugation table, which isn't wanted for Japanese (see [Requirements](#64-no-conjugation-for-verbs)) |

None of the entries gave the reading in kana, except 照れくさそう, which gave it in rōmaji. The [requirements](#63-furigana-for-words) ask for furigana on every word.

### 3.4 Looking up words

- Selecting 見上げる finds the saved 見上げた, through the dictionary form saved at the start of its notes.
- Selecting 灯台 finds 灯台.
- Selecting part of a word, such as 見上げ, finds nothing.

### 3.5 Speed

- Replies took 133–237 s, about the same as for Russian.
- Word explanations took 18–26 s, or 55 s with a conjugation.
- Studying the two sections took 165 s.

## 4. What breaks for Japanese

**Status:** fixed, as decided below, along with importing from the Library: Japanese is detected, Shift_JIS and EUC-JP files are read, Aozora Bunko markup is stripped (its heading notes become chapters), 第…章-style headings are recognized, passages and sections are sized by characters, and Japanese text is shown in Noto Sans JP. Japanese PDFs with horizontal text are read too (see 7.6.3); vertical text is untested. This section describes the problems as they were found.

### 4.1 Importing fails

The engine counts words with `str.split()`, which splits at spaces, and Japanese has none.

- The 1,052-character story counted as 18 "words". The importer needs 200, so it said "Found almost no text in tomoshibi.txt".
- Even past that check, the whole book would be a single passage. Passages are built up to 180 "words", and each paragraph counts as about one.
- Long paragraphs are split at sentence ends followed by whitespace. 。！？ aren't among the sentence ends, and they aren't followed by spaces.
- Section sizes (2,500 "words") are counted the same way.

The code is `split_long`, `split_book` and `import_file` in `book_buddy.py`.

**With SudachiPy:** the engine could count real words instead of spaces. Sudachi split all of 坊っちゃん (89,000 characters) in 0.1 s, into 51,000 words, leaving out punctuation. That's about 1.7 characters per word, because particles and endings such as を and た count as words. So 180 Sudachi words is less text than 180 English words. The passage and section sizes would need their own Japanese values, or the engine could count characters as before. Splitting at sentence ends is still needed either way; Sudachi doesn't do that.

**Decision:** size Japanese passages and sections by characters, not Sudachi's words. Adults read Japanese at about 500–600 characters a minute, against about 250 English words, so a word is worth roughly 2.3 characters. That gives about 420 characters per passage (180 words) and 5,800 per section (2,500 words). The sizes can be tuned after reading a book.

### 4.2 The language is detected as English

`detect_language` only tells Cyrillic from the rest: Russian or Ukrainian, otherwise English. For a Japanese book this means:

- The rule that tells Page to reply in the book's language is left out. Replies may come in English or in a mix.
- Section labels are asked for "in English".

The test only worked because the script set the language to Japanese.

The new libraries don't help here. Detecting Japanese from its kana and kanji is a few lines of code.

### 4.3 Chapter headings aren't recognized

`CHAPTER_RE` knows English and Russian words such as "Chapter" and "Глава". 第一章, 第1章, 第一部 and similar headings don't match, so the whole book falls under "Opening", with no chapters or parts.

### 4.4 Shift_JIS files and Aozora Bunko markup

This is from reading the code, not tested.

- Many Japanese text files, including those from Aozora Bunko, are in Shift_JIS. `read_text_file` only knows UTF-8 and old Russian encodings (Windows-1251, KOI8-R), so such a file would come out garbled.
- Aozora Bunko texts also carry markup:
  - ruby readings: 灯台《とうだい》
  - ｜ marking where a ruby reading starts
  - editor notes: ［＃…］
  - a header and footer around the text

This markup would show in the passage, and would be sent to the model.

The new libraries don't help with reading the file. Once the markup is stripped, losing the ruby readings matters less: Sudachi and jamdict supply readings for the words you save.

**Decision:** drop ruby readings on import, along with the rest of the markup. They aren't shown in the passage, and the model never gets them.

### 4.5 Smaller issues in the browser

- **How long a selection can be:** the browser offers the menu for a selection of at most 6 words and 80 characters, counting words by spaces. So a whole Japanese sentence of up to 80 characters counts as one "word" and gets the menu, while a Russian or English sentence doesn't.
  - Under the [requirements](#62-saving-a-selection-as-a-phrase-or-as-words) this is mostly useful: Save as words on a sentence lists all its words to pick from.
  - But Save as a phrase makes little sense for a whole sentence.
  - **Decision:** for Japanese, Save as words stays available up to 80 characters, but Save as a phrase is offered only up to about 20 characters.
- **Fonts:** Nunito and Onest have no Japanese characters, so the browser falls back to a Windows Japanese font, such as Yu Gothic. It reads fine but doesn't match the design.
  - **Decision:** serve Noto Sans JP with the app, as Nunito and Onest are served, for Japanese text. It adds several MB to the app; a subset with only the characters in common use would keep it smaller.

## 5. Search: nomic-embed-text and bge-m3

### 5.1 What was compared

Page can search the current book by meaning, with its `search_book` tool. The tool needs an embedding model, which turns each passage into a list of numbers that stands for its meaning. A search question is turned into numbers the same way, and the passages closest to it are returned: the best 3 go to Page.

- **`nomic-embed-text`** was the app's model until now. It's 274 MB, and it was trained mostly on English.
- **`bge-m3`** was trained on over 100 languages, including Russian and Japanese. It's 1.2 GB.

The question was whether `bge-m3` searches Russian and Japanese books better, and English ones at least as well.

### 5.2 How search was tested

- **Books:**
  - English: War and Peace and War, 614 passages
  - Russian: Бондианна в Россию с любовью, 438 passages
  - Japanese: 坊っちゃん by Natsume Sōseki, 156 passages

  The English and Russian books came from a read-only copy of `book_buddy.db`. 坊っちゃん is a public-domain novel from Aozora Bunko. The test script read it from Shift_JIS, stripped the Aozora markup, and split it into passages of about 570 characters, as a Japanese-aware importer would.
- **Questions:** 30 random passages per book, skipping front and back matter and very short passages. For each, `qwen3:30b-instruct` wrote search questions a reader might type days later, in its own words, without copying phrases from the passage:
  - **with names:** may use the names of people or places, for example "Gavrilo Princip assassinated Franz Ferdinand in Sarajevo, starting WWI"
  - **without names:** only describes what happens, for example "Young man kills royal couple in city, leading to global war"
  - **in English:** for the Russian and Japanese books only, because Page often searches in English, the language of its instructions

  Some Russian and Japanese "without names" questions first came out in English, so they were written again in the book's language. A few Japanese ones still use the book's nicknames, such as 赤シャツ (Red Shirt). The embedding models had no part in writing the questions.
- **Embedding:** both models embedded every passage of each book, through the engine's own `embed()`, which adds the prefixes `nomic-embed-text` expects.
- **Scoring:** for each question, every passage of the book was ranked the way `search_book` ranks them: by closeness of meaning, plus a small bonus for containing the exact question. The results show where the right passage landed:
  - **top 1:** the share of questions where it came first
  - **top 3:** the share where it was among the 3 that Page gets
  - **MRR:** the mean of 1/rank; 1.0 would mean always first
- **Check:** the test's `nomic-embed-text` vectors matched the ones the app had saved for both books exactly (cosine 1.0000). So the results show what Page actually got.

### 5.3 Search results

| Book | Questions | nomic-embed-text: top 3 | bge-m3: top 3 | nomic-embed-text: MRR | bge-m3: MRR |
|---|---|---|---|---|---|
| English | 60 | 80% | **90%** | 0.72 | **0.77** |
| Russian | 90 | 14% | **96%** | 0.13 | **0.87** |
| Japanese | 90 | 40% | **89%** | 0.36 | **0.82** |

By kind of question:

| Book | Question | Model | Top 1 | Top 3 | MRR | Median rank |
|---|---|---|---|---|---|---|
| English | with names | nomic-embed-text | 83% | 90% | 0.89 | 1 |
| English | with names | bge-m3 | 83% | 97% | 0.90 | 1 |
| English | without names | nomic-embed-text | 40% | 70% | 0.55 | 3 |
| English | without names | bge-m3 | 47% | 83% | 0.64 | 2 |
| Russian | with names | nomic-embed-text | 17% | 30% | 0.25 | 21 |
| Russian | with names | bge-m3 | 87% | 97% | 0.91 | 1 |
| Russian | without names | nomic-embed-text | 3% | 10% | 0.08 | 115 |
| Russian | without names | bge-m3 | 70% | 90% | 0.80 | 1 |
| Russian | in English | nomic-embed-text | 3% | 3% | 0.06 | 84 |
| Russian | in English | bge-m3 | 80% | 100% | 0.89 | 1 |
| Japanese | with names | nomic-embed-text | 40% | 47% | 0.48 | 5 |
| Japanese | with names | bge-m3 | 80% | 90% | 0.86 | 1 |
| Japanese | without names | nomic-embed-text | 27% | 40% | 0.35 | 14 |
| Japanese | without names | bge-m3 | 73% | 90% | 0.82 | 1 |
| Japanese | in English | nomic-embed-text | 13% | 33% | 0.24 | 34 |
| Japanese | in English | bge-m3 | 70% | 87% | 0.78 | 1 |

### 5.4 What the search results mean

- **Russian search barely worked with `nomic-embed-text`.** The right passage was in the top 3 for only 14% of questions. For questions without names, its typical rank was 115th of 438. This affected the Russian book already in the app.
- **`bge-m3` is far better for Russian and Japanese,** for every kind of question.
- **English didn't get worse.** Question by question, `bge-m3` ranked the right passage better for 16 of the 60 English questions, the same for 33, and worse for 11.
  - Most of the worse cases moved from 1st to 2nd or 3rd.
  - Two moved further: from 3rd to 24th, and from 15th to 38th.
  - Overall English is equal or slightly better. With 60 questions, the small lead may be chance, but nothing suggests it's worse.
- **Questions without names show the difference most.** They test understanding of meaning rather than matching a name. That's the case where search by meaning should beat a simple word search.
- **English questions now find Russian and Japanese passages:** 100% and 87% in the top 3, against 3% and 33%.

### 5.5 Costs of bge-m3

- **Size:** 1.2 GB on disk, against 274 MB.
- **Speed:** it embedded passages about 1.1–2.3 times as slowly, while Ollama was also busy with the chat model.

| Book | nomic-embed-text | bge-m3 |
|---|---|---|
| English | 215 s | 486 s |
| Russian | 263 s | 283 s |
| Japanese | 55 s | 115 s |

This happens once per book, when it's imported or re-indexed. A search embeds only one short question, so searching barely slows down.

### 5.6 The switch

- `EMBED_MODEL` in `book_buddy.py` is now `bge-m3`. The model must be installed with `ollama pull bge-m3`.
- Books embedded with `nomic-embed-text` re-index themselves with `bge-m3` the first time Page searches them. That search waits for the re-indexing: a few minutes for each of the two books.
- The test that compares the engine with the original lists this switch as an intended change.

## 6. Requirements for Japanese word entries

The app's design is in Figma: [Book Buddy Web App – Phase 0 Design](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA). 

These apply to words and phrases saved from Japanese text. Russian and English entries stay as they are.

**Status:** implemented. A selection counts as Japanese if it contains kana or kanji. The code:

| Part | Where |
|---|---|
| Splitting, lookup, word list, explanations | `japanese.py` (SudachiPy and jamdict) |
| Saving entries, typed `/addwords` and `/findwords` | `book_buddy.py`: `add_words`, `save_entries`, `explain_entry`, `find_words` |
| Lookup, word list, saving | `server/routes.py`: `GET …/words/find`, `GET …/words/split`, `POST /words` |
| The popup | `web/src/components/WordPopover.tsx` |
| Tests | `tests/test_server.py` (Japanese words), `web/e2e/reading.spec.ts` |

Japanese books can be imported from the Library (see [7.6](#76-importing-books-from-the-library)).

### 6.1 Selecting text: phrase first, then words

When you select Japanese text in the passage, the passage's word list is searched in two steps:

1. **As a phrase:** the selection is looked up as it is, without splitting. If a saved entry has exactly that text, the popup shows it, and the search stops.
2. **As words:** if not, the selection is split into words with SudachiPy, and each word is looked up in the list by its dictionary form or its text form (see [What's saved](#611-whats-saved)).
   - **If any words are found,** the popup shows the entries of all of them. Words that aren't saved are ignored.
   - **If none are found,** the popup offers to save the selection, as described [below](#62-saving-a-selection-as-a-phrase-or-as-words).

For example, with the phrase 猫の手も借りたい and the words 灯台 and 見上げる saved:

| Selection | Found by | Popup shows |
|---|---|---|
| 猫の手も借りたい | Step 1, as a phrase | The phrase's entry |
| 灯台を見上げた | Step 2: 灯台, を, 見上げる, た | The entries for 灯台 and 見上げる |
| 見上げた | Step 2: 見上げる, た | The entry for 見上げる |
| 階段を上る | Nothing found | The save popup |

Only a selection with exactly a saved phrase's text finds it in step 1. Selecting part of a saved phrase, or more text around it, doesn't, unless step 2 finds words from it.

If any word in the selection is saved, the save popup doesn't appear. To save other words from that text, select a smaller piece that contains no saved words. (Not done: the popup of saved entries could also offer a link to the save options.)

#### 6.1.1 What's saved

- **A phrase** is saved as is: the selection's text, after the punctuation around it is removed.
- **A word** is saved with both forms that Sudachi's split gives its piece: its **dictionary form** and its **text form**.

| Form | Example, from 灯台を見上げた | Used for |
|---|---|---|
| Dictionary form | 見上げる | The entry's headword and its furigana; the jamdict lookup; matching later selections |
| Text form | 見上げ | Finding the word in its passage, so the explanation gets the passage as context |

- **The dictionary form** matches the word in any inflection. 見上げた, 見上げて and 見上げない all split into a piece whose dictionary form is 見上げる, so selecting any of them later finds the entry.
- **The text form** is a piece of the passage the word was saved under, so a plain text search always finds it there. The explanation therefore always gets the passage, and the model is told the exact form used, so it explains that occurrence, for example "見上げ (in 見上げた): Tomas looks up at the lighthouse". This replaces the engine's current check of whether a word occurs in the passage, which fails for Japanese: it doesn't find 見上げた in the middle of 灯台を見上げた, and a dictionary form like 見上げる never appears in the text as is.
- **The text form is a fragment.** Sudachi's piece for 見上げた is 見上げ, without the ending た. That's enough to find it, but when it's shown to the model or to you, it reads better with the text around it, as in "見上げ (in 見上げた)".
- **A later selection** can match a saved word by either form.
- **Storage:** the `words` table has two more columns: `form`, the text form, and `kind`, `word` or `phrase`. They're added to an existing database when the app starts, without losing saved words. For Russian and English words, and for entries saved before, both are empty, and nothing changes for them.
- **Typed `/addwords`** has no popup. A Japanese item that's a single word, with particles or endings at most, is saved as a word in its dictionary form; anything longer is saved as a phrase.

### 6.2 Saving a selection: as a phrase, or as words

When neither the phrase nor any of its words is saved, the popup offers two main options:

1. **Save as a phrase:** the whole selection becomes a single entry, treated as a phrase.
2. **Save as words:** the popup lists the words a Japanese morphological analyzer finds in the selection, each with a checkbox. Each checked word is treated as a word. **Confirm** sends all the checked words, and each one gets its own entry.

For example, selecting 灯台を見上げた and choosing Save as words might list:

| ☐ | Word in the text | Dictionary form |
|---|---|---|
| ☑ | 灯台 | 灯台 (とうだい) |
| ☐ | を | を |
| ☑ | 見上げ | 見上げる (みあげる) |
| ☐ | た | た |

Confirm then creates two entries, 灯台 and 見上げる.

Your choice decides what's a word and what's a phrase, not the model. Today the model decides the part of speech, and "phrase" is one of its answers. For Japanese, your choice replaces that guess.

How the list works:

- **What starts checked:** nothing, with Confirm disabled until a word is checked.
- **Each row** shows the word as it appears in the text, then its dictionary form and reading if they differ, and its part of speech: 見上げ  見上げる (みあげる) · verb.
- **Particles and endings** such as を and た are listed, but dimmed, since they're rarely worth an entry.
- **Longer dictionary words** made of several pieces, such as 灯台守 from 灯台 + 守, are listed just before their pieces (see [6.5.4](#654-how-they-work-together)).
- **Punctuation** is left out.
- **Selection length:** Save as words takes a selection of up to 80 characters; Save as a phrase only up to 20 (see [4.5](#45-smaller-issues-in-the-browser)).

### 6.3 Furigana for words

- A word's entry includes its furigana: its reading in hiragana, so you know how to pronounce it, for example 見上げる (みあげる).
- A phrase's entry has no furigana.
- A word written only in kana has no separate reading, since it's its own reading.

An entry's notes look like this, with the reading and part of speech first:

```
見上げる
(みあげる, verb) to look up at; to raise one's eyes
In this passage: Thomas silently looked up at the lighthouse.
Other senses: 2. to look up to; to admire; to respect
```

The first line is the dictionary sense the model picked as the one meant in the passage. The Words tab shows it, and the rest opens below it.

### 6.4 No conjugation for verbs

- A Japanese verb's entry has no conjugation: no table of forms, and no request to the model for one.
- It still gives the dictionary form and the meaning, as for other words.

### 6.5 The two dictionary libraries

The core of a word entry comes from two offline dictionaries; the model adds only what the word means in the passage. Both are installed in the project (`pyproject.toml`).

#### 6.5.1 Installing them

From the repo folder:

```
uv add sudachipy sudachidict_core
uv add jamdict jamdict-data
```

`uv add` installs them into the project's `.venv` and records them in `pyproject.toml` and `uv.lock`. On another computer, `uv sync` installs them from those files.

To check that they work:

```
uv run python -c "from sudachipy import Dictionary; print([(m.surface(), m.dictionary_form(), m.reading_form()) for m in Dictionary().tokenizer().tokenize('灯台を見上げた')])"
uv run python -c "from jamdict import Jamdict; print(Jamdict().lookup('見上げる').entries[0])"
```

The first lists 灯台, を, 見上げ and た, with dictionary forms and readings in katakana. The second prints the entry for 見上げる, with its reading みあげる and English meanings.

If they fail with `UnicodeEncodeError`, the console can't show Japanese. In PowerShell, run `$env:PYTHONIOENCODING = "utf-8"` first.

#### 6.5.2 SudachiPy: splits the text into words

`sudachipy` 0.7.0, with its dictionary `sudachidict_core` (about 190 MB installed), is a Japanese morphological analyzer. It splits a piece of text into pieces (morphemes), and gives each piece:

- **Text** (`surface()`): the piece exactly as it appears. Joined together, the pieces give back the original text.
- **Dictionary form** (`dictionary_form()`): what you'd look it up as, for example 見上げ → 見上げる. For words that don't inflect, it's the same as the text.
- **Reading** (`reading_form()`): in katakana, and of the text piece, not of the dictionary form. So 見上げ reads ミアゲ, not ミアゲル.
- **Normalized form** (`normalized_form()`): evens out spelling variants, for example 引越し and 引っ越し both become 引っ越し.
- **Part of speech** (`part_of_speech()`): noun, verb, particle, auxiliary and so on.

For 灯台を見上げた:

| Text | Dictionary form | Reading | Part of speech |
|---|---|---|---|
| 灯台 | 灯台 | トウダイ | noun |
| を | を | ヲ | particle |
| 見上げ | 見上げる | ミアゲ | verb |
| た | た | タ | auxiliary (past tense) |

In the popup's checkbox list, each row comes from one piece. It shows the text as it appears in the passage, so you recognize it. The dictionary form is used to look it up and to save the entry.

It reads the whole sentence when it splits, so it picks readings and boundaries more accurately when given the sentence around the selection than the selection alone.

Use `Dictionary().tokenizer()`; the older `Dictionary().create()` is deprecated.

#### 6.5.3 jamdict: looks words up in JMdict

`jamdict` 0.1a11, with its data `jamdict-data` (about 360 MB installed), looks words up offline in JMdict, a free Japanese–English dictionary of about 200,000 entries. Each entry has:

- the word in kanji
- its reading in kana, which becomes the furigana
- its English meanings, numbered by sense
- its part of speech, such as "Ichidan verb, transitive" or "expressions"

For the test words:

| Looked up | Reading | Meanings |
|---|---|---|
| 見上げる | みあげる | 1. to look up at; to raise one's eyes 2. to look up to; to admire; to respect |
| 灯台 | とうだい | 1. lighthouse 2. an old-fashioned oil lamp on a wooden pole |
| 猫の手も借りたい | ねこのてもかりたい | extremely busy; wanting even the help of a cat (an expression) |
| 照れくさい | てれくさい | embarrassing; awkward |

JMdict is licensed under CC BY-SA, which asks for attribution, for example in the app's Help.

#### 6.5.4 How they work together

1. **Save as words:** SudachiPy splits the selection, and each checked word is looked up in jamdict by its **dictionary form**, not as it appears in the text.
2. **Save as a phrase:** the whole selection is looked up in jamdict as it is, without splitting. Sudachi would break 猫の手も借りたい into 猫 / の / 手 / も / 借り / たい, but JMdict has it as one expression.
3. **Longer dictionary words:** Sudachi's pieces can be shorter than JMdict's entries. It splits 灯台守 into 灯台 + 守, but JMdict has 灯台守, "lighthouse keeper". So the list should also check whether neighbouring pieces together form a dictionary entry, and offer that as one word.
4. **Words with more than one entry:** 上手 has two, じょうず (skilful) and うわて (upper part, superior). Sudachi's reading, from the sentence, picks the matching entry. The model can still correct the sense from the passage.
5. **Furigana:** the reading of the dictionary form comes from the jamdict entry (見上げる → みあげる). It doesn't come from Sudachi, whose reading is of the text piece (ミアゲ).
6. **Not found:** particles and endings such as を and た aren't looked up. Names, rare words and newer slang may be missing from JMdict; those fall back to the model, as all words do today.
7. **The model's part:** it always gets the dictionary entry, the passage the word was saved from, and the word's text form there. It says which sense applies and what the word means there. It no longer has to supply the meaning or the reading.

## 7. Implementation

Section 6 is implemented, and so is importing books from the Library, Japanese ones included (7.6). All tests pass:

- 115 Python tests, including the Japanese word, Library and PDF tests, and the comparison against the original engine
- 9 unit tests
- 24 browser tests, including one for Japanese words and one for the Library

Sections 7.1–7.5 describe the Japanese word entries. They were first tested on Japanese passages written straight into a test database, before a Japanese book could be imported; 7.6 describes importing.

### 7.1 What you see when you select Japanese text

- **Saved entries first.** If the selection exactly matches a saved phrase, its entry appears. Otherwise Sudachi splits it into words and every saved one is shown, matched by its dictionary form or as it appears in the text. So 灯台を見上げた finds 灯台 and 見上げる.
- **If nothing is saved,** the menu offers **Save as phrase** (only up to 20 characters), **Save as words** and **Cancel**.
- **Save as words** opens a checkbox list. Each row shows the word as it appears in the text, then its dictionary form and reading if they differ, and its part of speech, for example 見上げ  見上げる (みあげる) · verb.
  - Nothing starts checked, and Confirm stays disabled until you check something.
  - Particles and endings are dimmed, and punctuation is left out.
  - Longer dictionary words such as 灯台守 appear just before their pieces.
- **An entry** puts the reading and part of speech first, followed by the dictionary sense meant here, what it means in this passage, and any other senses. Phrases get no reading, and no verb gets a conjugation.

### 7.2 How it's built

- **`japanese.py`** is a new module holding all the Japanese work: splitting with Sudachi, the lookup, the word list, and explanations. The reading and meanings come from JMdict, and the model only picks the sense and explains it in the passage. When JMdict lacks a word, the model explains it as before.
- **The engine** loads that module only when Japanese text comes up, so English and Russian books work exactly as before.
- **Storage:** the `words` table gets two columns, `form` (the text form) and `kind` (word or phrase). They're added to an existing database on startup without losing anything; words saved before just leave them empty.
- **Typed `/addwords`** saves a single Japanese word as a word, and anything longer as a phrase. **Typed `/findwords`** uses the same lookup as selecting text.

Section 6 lists where the code lives, the settled details of the word list, and a sample entry.

### 7.3 Testing with the real model

For 見上げる, the model first picked the sense "to admire" and invented feelings to support it. The prompt was tightened: prefer the literal sense, and say only what the text shows. It now gives "to look up at" and sticks to the text. Explanations took 8–57 s.

### 7.4 Not done

- **A link from the saved-entries popup to the save options:** section 6 still lists this as an idea, so it was left out.
- **The JMdict attribution** its license asks for: it belongs in the Help dialog, which doesn't exist yet.

### 7.5 Before using it

Restart the server, to load the new code and add the two columns to the database.

### 7.6 Importing books from the Library

Books can now be imported and switched from the Library, and a Japanese book can be imported. All tests pass: 115 Python tests, including the comparison against the original engine, 9 unit tests and 24 browser tests.

#### 7.6.1 The Library

The Library opens from the header and follows the Figma design, screen [07 Library](https://www.figma.com/design/5oeZpLP34hnjQRspPgl9iA?node-id=3-530):

- **The book list** shows each book's number, title, and status with its study progress, such as "reading · 2/4 studied" or "paper book · ch. 4". The current book is highlighted. Clicking another book switches to it; switching waits until Page isn't busy.
- **Add book** opens a form:
  - **File:** a `.txt` or `.pdf` file from the `books` folder, whose path the form shows. With no file, it adds a paper book.
  - **Title**, filled in from the file name until you type one, and an optional **Author**.
  - **Start reading it now**, checked to start with.
- **The first-run screen**, shown when there are no books, has an Add book button too.
- **Remove book…** opens a step where you choose a book (the current one to start with) and see what removing it deletes: its passages, study sections, chat messages, saved words, notes, tasks and journal entries. **Remove book** then deletes them, as `/remove` does. The book file stays in the books folder, so it can be imported again. Removing waits until Page isn't busy, and removing the current book leaves no current book.

#### 7.6.2 Importing in the background

Reading a file and indexing its passages for search take minutes for a long book, so they run outside the job slot, as the plan describes:

- The header shows the progress, for example "Importing “坊っちゃん”: 40%", with a **Cancel** button. You can keep reading and talking meanwhile.
- Only the final save takes the job slot. If Page is busy replying, the import waits for it.
- A note in the conversation says when the book is added, with its numbers of passages and sections, or why it couldn't be.
- One import runs at a time. A paper book, which has nothing to read, is added at once.

#### 7.6.3 Japanese books

As decided in section 4:

- **Detection:** a book is Japanese if most of its letters are kana and kanji, with enough kana to tell it from Chinese. Its section labels are then asked for in Japanese, and Page replies in Japanese.
- **Encodings:** Shift_JIS and EUC-JP files are read, as well as UTF-8. Russian files in Windows-1251 and KOI8-R still read as before.
- **Aozora Bunko files:** the title block, the notes on symbols and the colophon (底本：…) are dropped, and so are ruby readings 《…》, ｜ and editor's notes ［＃…］. Aozora's own heading notes, such as ［＃「一」は中見出し］, become the chapter headings; a 大見出し becomes a part that holds the chapters after it.
- **Paragraphs:** each line is a paragraph, as in Japanese text files.
- **Headings** in plain files: 第一章, 第1章 and the like, also printed with spaces (第　一　章); 第…部, 第…編 and 第…巻 as parts that hold chapters; a line with only a number; and 序章, 終章, プロローグ, エピローグ, あとがき and similar. A 章 holds the numbered scenes after it, as "第一章 › １", while 終章 and あとがき stand beside the chapters. A number is a heading only on its own line or before a space or a dot, so a sentence such as "１、１と回した後…" isn't one, and neither is a line with 。.
- **Back matter**, kept for reading but not studied: 注, 訳注, 参考文献, 索引, 目次 and 謝辞.
- **Size:** passages of about 420 characters and sections of about 5,800, counting about 2.3 characters as one English word. Long paragraphs are split at 。！？.
- **PDFs:** a PDF breaks text into printed lines, about 30 characters each in a Japanese book. They're joined back into paragraphs without spaces: a paragraph starts with an indent (　) or an opening quote (「, 『), or after a short line that ends a sentence. Stray spaces between Japanese characters, and the byte-order mark some PDFs carry, are removed. Chapters come from the PDF's bookmarks, as for other PDFs. Tested on 容疑者Ｘの献身 (327 pages): it reads as 419 passages of about 460 characters in 19 chapters, １章 to １９章.
- **Page numbers in PDFs:** a short line near a page's top or bottom whose number goes up with the page, such as "12", "- 12 -" or "第 12 页", is a page number and is dropped (one per page). Other lines with only a number stay, as headings. When a PDF has no such numbering, a number alone on a page's first or last line is still taken for a page number.
- **Aozora texts printed to PDF:** their notes (［＃…］) and rules (-----) stay on lines of their own, so the headings between them aren't joined into the text, and the Aozora cleanup then removes them as for text files. Tested on 白夜行 (391 pages, no bookmarks): 1,056 passages in 13 chapters of 105 numbered scenes, 第一章 › １ to 第十三章 › 14.
- **Font:** Japanese text is shown in Noto Sans JP, served with the app like Nunito and Onest. It comes in many small files by character range, and the browser loads only the ones a page needs.

#### 7.6.4 Where the code is

| Part | Where |
|---|---|
| Detecting Japanese, reading encodings and PDFs, sizing and splitting | `book_buddy.py`: `detect_language`, `read_japanese_file`, `japanese_pdf_text`, `word_count`, `split_long`, `split_book` |
| Importing in two steps | `book_buddy.py`: `prepare_import` (read, split, embed), `save_import` (store), `add_prepared_book`; `import_file` still does both, for the terminal and Page's tools |
| Aozora Bunko markup | `japanese.py`: `clean_aozora` |
| Importing in the background | `server/imports.py` |
| Book files, adding a book, cancelling an import | `server/routes.py`: `GET /books/files`, `POST /books`, `POST /import/cancel` |
| The Library and Add book | `web/src/components/Library.tsx`; the header in `Header.tsx` |
| Tests | `tests/test_server.py` (the Library), `web/e2e/reading.spec.ts`; the test book, in Aozora format and Shift_JIS, is in `tests/conftest.py` |

The tests use a books folder of their own, never the real one.

#### 7.6.5 A real import: 坊っちゃん

坊っちゃん by Natsume Sōseki, downloaded from Aozora Bunko as is (Shift_JIS, with markup), was imported with the real models:

- **Import:** 161 passages in 11 chapters (一 to 十一) and 20 sections. Reading, splitting and indexing took 69 s.
- **Studying** the first section took 227 s. Its label came out in Japanese, 幼少の無鉄砲と家庭の歪み, and its study notes in English. At that pace, studying the whole book in the background takes over an hour, but reading can start at once.
- **Search:** the Japanese question 母親が死んだ時のこと ("when his mother died") found the right passage.

#### 7.6.6 Not covered

- **Japanese PDFs with vertical text** (縦書き) are untested. Horizontal text works (see 7.6.3).
- **Removing a book** from the Library, as described above.

#### 7.6.7 Trying it

1. Restart the server.
2. Put a Japanese `.txt` file in the `books` folder. From Aozora Bunko, unzip the download and use the `.txt` inside.
3. Open **Library → Add book**, choose the file, and choose **Import book**.

### 7.7 A Japanese PDF: 容疑者Ｘの献身

The PDF in the `books` folder, `the_devotion_of_suspect_x.pdf` (容疑者Ｘの献身, 327 pages), can be imported. One fix was needed first. The file was only read locally, through the import's reading and splitting steps; it wasn't imported, nothing was saved, and nothing was sent anywhere.

#### 7.7.1 What already worked

- **Text:** the text is horizontal and extracts cleanly.
- **Language:** the book is detected as Japanese.
- **Chapters:** they come from its bookmarks, １章 to １９章.

#### 7.7.2 What was fixed

A PDF breaks text into printed lines of about 30 characters, and the importer treated each line as a paragraph. That cut sentences mid-word, for example 「…一番早 / いかなって」. For Japanese PDFs, lines are now joined back into paragraphs without spaces:

- A paragraph starts with an indent (　) or an opening quote (「 or 『), or after a short line that ends a sentence.
- Stray spaces between Japanese characters are removed too, as in それ は → それは, along with the byte-order mark on the title page.

English and Russian PDFs keep the old rule.

#### 7.7.3 The result

- **Passages:** 420 passages of about 460 characters in 19 chapters, and the passages read as proper paragraphs.
- **Tests:** a test covers the line joining (`tests/test_engine.py`), and all 115 Python tests pass.
- **Notes:** 7.6.3 describes how Japanese PDFs are read. Horizontal text works; vertical text (縦書き) is untested.

#### 7.7.4 Importing it

Restart the server, open **Library → Add book**, choose `the_devotion_of_suspect_x.pdf`, give it a title such as 容疑者Ｘの献身, and choose **Import book**. Indexing 420 passages with `bge-m3` should take about three minutes, and you can keep reading meanwhile.

## 8. Bug fixes

### 8.1 A Japanese book got a Russian reply, copied from another book

#### 8.1.1 What happened

After importing 容疑者Ｘの献身 (see 7.7) and pressing Next, Page's reply in the conversation area was in Russian, and about the Russian book (Бондианна в Россию с любовью), not the Japanese one.

Page didn't write a Russian reply about the Japanese book: it copied, word for word, an earlier reply about the Russian book. That's why both the language and the content were Russian.

#### 8.1.2 The causes

- **Every Next sent exactly the same opener,** "(I just read the passage above. Start the discussion about it.)". The recent chat Page sees contained that same message followed by the same reply, and the model repeated the reply. This had already happened with the Russian book: the replies to passages 5 and 6 are identical too.
- **Passage 1 of the Japanese book was only its title,** 容疑者Ｘの献身. With nothing to discuss, the model fell back on copying, and ignored the instruction to reply in Japanese.

It wasn't the context limit: the whole request was only about 6,000 tokens, and the prompt itself was right, with the Japanese passage and the rule to reply in Japanese.

#### 8.1.3 The fixes

- **Each Next opener now names the passage, chapter and reply language,** for example "(I just read the passage above: passage 2 of 'The devotion of suspect x', １章. Start the discussion about it, in Japanese.)". It starts like the old opener, so the conversation still shows it as "(read the next passage)". The code is `next_opener` in `book_buddy.py`.
- **In a newly imported Japanese book,** a title page alone, under 40 characters before the first chapter, no longer becomes passage 1 (`split_book`).
- **The comparison test** with the original engine lists both changes as intended, along with the Japanese example section label added with importing (7.6), which it hadn't listed yet.

All tests pass: 115 Python tests, including the comparison against the original, and 24 browser tests.

#### 8.1.4 Checked with the real model

On a copy of the real database, pressing Next on the Japanese book gave a Japanese reply about passage 2. It quoted 午前七時三十五分、石神は… and ended with a question about it. The reply began by apologizing for the earlier answer, which is still in the recent chat the model sees.

#### 8.1.5 What's still in the database

- **The copied reply** and its opener are still saved under passage 1 of the Japanese book, and the model still sees them as recent chat. They can be deleted, after a backup; the browser can't delete messages yet.
- **The book imported before the fix** keeps its title page as passage 1. Pressing Next moves on to the real text, so it doesn't matter in practice.

To pick up the fix, restart the server, then press **Next** on the Japanese book.
