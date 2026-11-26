# Japanese processing

Can Book Buddy read and discuss a Japanese book, and save Japanese words, as well as it does a Russian one? This note records a test with the real model, what breaks for Japanese, and what it would take to fix it. It also records a comparison of two embedding models for searching books by meaning, which led to switching the app to `bge-m3`. Apart from that switch, nothing in the repo was changed.

## Contents

- [Summary](#summary)
- [How it was tested](#how-it-was-tested)
- [Test results](#test-results)
  - [Reading and discussing](#reading-and-discussing)
  - [Study notes](#study-notes)
  - [Saving words](#saving-words)
  - [Looking up words](#looking-up-words)
  - [Speed](#speed)
- [What breaks for Japanese](#what-breaks-for-japanese)
  - [Importing fails](#importing-fails)
  - [The language is detected as English](#the-language-is-detected-as-english)
  - [Chapter headings aren't recognized](#chapter-headings-arent-recognized)
  - [Word explanations often miss the passage](#word-explanations-often-miss-the-passage)
  - [Verb conjugations are wrong](#verb-conjugations-are-wrong)
  - [Shift_JIS files and Aozora Bunko markup](#shift_jis-files-and-aozora-bunko-markup)
  - [Smaller issues in the browser](#smaller-issues-in-the-browser)
- [Search: nomic-embed-text and bge-m3](#search-nomic-embed-text-and-bge-m3)
  - [What was compared](#what-was-compared)
  - [How search was tested](#how-search-was-tested)
  - [Search results](#search-results)
  - [What the search results mean](#what-the-search-results-mean)
  - [Costs of bge-m3](#costs-of-bge-m3)
  - [The switch](#the-switch)
- [What it would take](#what-it-would-take)
  - [Needed for Japanese to work like Russian](#needed-for-japanese-to-work-like-russian)
  - [Follow-ups](#follow-ups)

## Summary

- **The model handles Japanese about as well as Russian.** `qwen3:30b-instruct` discussed the text in natural Japanese, quoted it accurately, and explained words and idioms correctly.
- **Book Buddy itself doesn't support a Japanese book yet.** The importer refuses it, because the engine counts words by spaces. The language is also detected as English, and chapter headings aren't recognized.
- **Saving words mostly works.** Explanations were good, but they often lack the passage as context, and verb conjugations come out in a layout that doesn't fit Japanese.
- **Search by meaning needed a better embedding model.** `nomic-embed-text` found the right passage in the top 3 for only 40% of Japanese questions and 14% of Russian ones. `bge-m3` found it for 89% and 96%, and did at least as well in English (90% against 80%). The app now uses `bge-m3`.

## How it was tested

- **Database:** a throwaway one. The real `book_buddy.db` and the `books` folder weren't touched.
- **Book:** a short original Japanese story written for the test, 灯台守の娘. It has two chapters (第一章, 第二章), about 1,050 characters, with dialogue in 「」 and the idiom 猫の手も借りたい.
- **Without the model:** the engine's own functions were checked on the story: splitting, language detection, heading detection and word matching.
- **Workaround for the importer:** the importer refuses the book, so the test script put the passages into the database itself, the way a Japanese-aware importer would. It made 4 passages of about 180–340 characters, split chapters at 第…章, and set the book's language to Japanese.
- **With the model:** after that, everything ran through the normal engine with the real models (`qwen3:30b-instruct`, and `nomic-embed-text` for search):
  1. studying both sections
  2. Next with its discussion, twice
  3. a question in Japanese, and one in English
  4. saving four words, each from the passage it appears in, as when selecting it in the browser

## Test results

### Reading and discussing

- After Next, Page opened the discussion in natural Japanese. It quoted the text accurately, for example 「まるで必要とされることを恨んでいるかのようだった」, and ended with a good question for the reader.
- A question in Japanese (マラはどうしてトマスに何も答えなかったのでしょう？) got a thoughtful answer that drew on the text.
- A question in English got an answer in Japanese. A Russian book behaves the same way, because the language rule tells Page to reply in the book's language.
- That English question asked about the cat idiom, which comes in the next passage. Page said it isn't in the text. That's correct, since Page only sees what you've read so far.

### Study notes

- The notes were in English with verbatim Japanese quotes, as for Russian.
- The section labels were in Japanese: 灯台の夜の静けさ and 夜の救助の光.
- One misreading: the notes called Tomas "her father". The story never says what Tomas is to Mara. The mistake leaked into a later discussion (無表情な父親の顔). This kind of error isn't specific to Japanese.
- The notes also spelled Mara as "Maara" once.

### Saving words

| Word | Passage given to the model | Result |
|---|---|---|
| 灯台 | Yes | Good: "(noun) A lighthouse…", plus what it means in the passage |
| 猫の手も借りたい | Yes | Good: explained as an idiom ("so busy that even a cat's hand would be welcome"), and in context |
| 照れくさそう | Yes | Good: meaning, reading (terekusasō), and context |
| 見上げた | No | The meaning and dictionary form (見上げる) are right. The conjugation table is wrong (see [below](#verb-conjugations-are-wrong)) |

### Looking up words

- Selecting 見上げる finds the saved 見上げた, through the dictionary form saved at the start of its notes.
- Selecting 灯台 finds 灯台.
- Selecting part of a word, such as 見上げ, finds nothing.

### Speed

- Replies took 133–237 s, about the same as for Russian.
- Word explanations took 18–26 s, or 55 s with a conjugation.
- Studying the two sections took 165 s.

## What breaks for Japanese

### Importing fails

The engine counts words with `str.split()`, which splits at spaces, and Japanese has none.

- The 1,052-character story counted as 18 "words". The importer needs 200, so it said "Found almost no text in tomoshibi.txt".
- Even past that check, the whole book would be a single passage. Passages are built up to 180 "words", and each paragraph counts as about one.
- Long paragraphs are split at sentence ends followed by whitespace. 。！？ aren't among the sentence ends, and they aren't followed by spaces.
- Section sizes (2,500 "words") are counted the same way.

The code is `split_long`, `split_book` and `import_file` in `book_buddy.py`.

### The language is detected as English

`detect_language` only tells Cyrillic from the rest: Russian or Ukrainian, otherwise English. For a Japanese book this means:

- The rule that tells Page to reply in the book's language is left out. Replies may come in English or in a mix.
- Section labels are asked for "in English".

The test only worked because the script set the language to Japanese.

### Chapter headings aren't recognized

`CHAPTER_RE` knows English and Russian words such as "Chapter" and "Глава". 第一章, 第1章, 第一部 and similar headings don't match, so the whole book falls under "Opening", with no chapters or parts.

### Word explanations often miss the passage

`occurs_in` decides whether the passage goes into the word-explanation request. It splits the passage into words at anything that isn't a letter or digit. In Japanese, a "word" is then a whole run of text between punctuation marks. The check only succeeds when the selected word starts such a run, right after 、 or 。.

So 灯台 and 照れくさそう were explained with their passage, but 見上げた (in 灯台を見上げた) was explained without it. Without the passage, the explanation can't say what the word means in context.

### Verb conjugations are wrong

For a verb, the engine asks the model for a conjugation. It has example layouts only for some languages (`VERB_EXAMPLES`). Japanese falls back to a layout that lists each tense by person, which doesn't fit Japanese. The result for 見上げた:

```
Present: 私は見上げる、あなたは見上げる、彼は見上げる、…
Past: 私は見上げた、あなたは見上げた、…
Future: 私は見上げるつもりです、…
Imperative: 見上げて、見上げてください、見上げてください、…
```

Japanese verbs don't change with the person. What a learner needs is the verb's forms: dictionary, ます, て, た, ない, potential, passive, causative, volitional and imperative (見上げろ).

### Shift_JIS files and Aozora Bunko markup

This is from reading the code, not tested.

- Many Japanese text files, including those from Aozora Bunko, are in Shift_JIS. `read_text_file` only knows UTF-8 and old Russian encodings (Windows-1251, KOI8-R), so such a file would come out garbled.
- Aozora Bunko texts also carry markup:
  - ruby readings: 灯台《とうだい》
  - ｜ marking where a ruby reading starts
  - editor notes: ［＃…］
  - a header and footer around the text

This markup would show in the passage, and would be sent to the model.

### Smaller issues in the browser

- **Selections:** a selection counts as a phrase if it has at most 6 words and 80 characters. Words are counted by spaces, so a whole Japanese sentence of up to 80 characters still gets the Save word menu. A Russian or English sentence doesn't.
- **Fonts:** Nunito and Onest have no Japanese characters, so the browser falls back to a Windows Japanese font, such as Yu Gothic. It reads fine but doesn't match the design.
- **Search:** this test still used `nomic-embed-text`, which turned out to be weak for Japanese (see [Search](#search-nomic-embed-text-and-bge-m3)). The app now uses `bge-m3`.

## Search: nomic-embed-text and bge-m3

### What was compared

Page can search the current book by meaning, with its `search_book` tool. The tool needs an embedding model, which turns each passage into a list of numbers that stands for its meaning. A search question is turned into numbers the same way, and the passages closest to it are returned: the best 3 go to Page.

- **`nomic-embed-text`** was the app's model until now. It's 274 MB, and it was trained mostly on English.
- **`bge-m3`** was trained on over 100 languages, including Russian and Japanese. It's 1.2 GB.

The question was whether `bge-m3` searches Russian and Japanese books better, and English ones at least as well.

### How search was tested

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

### Search results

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

### What the search results mean

- **Russian search barely worked with `nomic-embed-text`.** The right passage was in the top 3 for only 14% of questions. For questions without names, its typical rank was 115th of 438. This affected the Russian book already in the app.
- **`bge-m3` is far better for Russian and Japanese,** for every kind of question.
- **English didn't get worse.** Question by question, `bge-m3` ranked the right passage better for 16 of the 60 English questions, the same for 33, and worse for 11.
  - Most of the worse cases moved from 1st to 2nd or 3rd.
  - Two moved further: from 3rd to 24th, and from 15th to 38th.
  - Overall English is equal or slightly better. With 60 questions, the small lead may be chance, but nothing suggests it's worse.
- **Questions without names show the difference most.** They test understanding of meaning rather than matching a name. That's the case where search by meaning should beat a simple word search.
- **English questions now find Russian and Japanese passages:** 100% and 87% in the top 3, against 3% and 33%.

### Costs of bge-m3

- **Size:** 1.2 GB on disk, against 274 MB.
- **Speed:** it embedded passages about 1.1–2.3 times as slowly, while Ollama was also busy with the chat model.

| Book | nomic-embed-text | bge-m3 |
|---|---|---|
| English | 215 s | 486 s |
| Russian | 263 s | 283 s |
| Japanese | 55 s | 115 s |

This happens once per book, when it's imported or re-indexed. A search embeds only one short question, so searching barely slows down.

### The switch

- `EMBED_MODEL` in `book_buddy.py` is now `bge-m3`. The model must be installed with `ollama pull bge-m3`.
- Books embedded with `nomic-embed-text` re-index themselves with `bge-m3` the first time Page searches them. That search waits for the re-indexing: a few minutes for each of the two books.
- The test that compares the engine with the original lists this switch as an intended change.

## What it would take

### Needed for Japanese to work like Russian

1. **Measure text length in a way that works without spaces.** For Japanese (and Chinese), count characters, with about 2.5 characters standing for one English word. That keeps passages and sections about as long as now. Use the same measure for the import check, passage size, section size and long-paragraph splitting.
2. **Split long paragraphs at 。！？** and at closing 」 after them, without needing a space.
3. **Detect Japanese** from hiragana, katakana and kanji, and add a Japanese example section label.
4. **Recognize Japanese headings:** 第…章, 第…部 and 第…巻, with kanji or digits. 部 and 巻 would be parts that contain chapters, like Часть and Том.
5. **Check whether a word is in the passage by plain substring for Japanese.** Also try the dictionary form from the model's answer, because a selected inflected verb such as 見上げた should still match.
6. **Add a Japanese conjugation layout** to `VERB_EXAMPLES`, listing the verb's forms instead of persons. A Japanese dictionary library such as SudachiPy or fugashi could build the forms the way pymorphy3 does for Russian. Asking the model with the right layout would also work, marked "may be wrong", as now.

These are all in `book_buddy.py`. The test that compares the engine with the original would need these changes added to its list of intended differences.

### Follow-ups

- **Encodings and markup:** read Shift_JIS (and EUC-JP), and strip Aozora Bunko markup. Ruby readings could be kept for the reader, but should be left out of what the model gets.
- **Selections:** for Japanese, judge a selection by characters, for example up to 15, not by spaces.
- **Fonts:** serve a Japanese font such as Noto Sans JP, or name one in the font list, so Japanese text is sized and spaced to fit the design.
- **Study notes:** the misreading of who Tomas is shows that notes can state guesses as facts. Asking the model not to guess relationships the text doesn't state would help, for every language.
