# Capture2Text: OCR a folder of Japanese images

`ocr_folder.cmd` runs Capture2Text on every image in a folder and saves all the text to one file. The images are read in file-name order. Capture2Text makes predictable mistakes with Japanese kana, and the script fixes most of them automatically. The rules are described below.

## Table of contents

- [Running the script](#running-the-script)
  - [Drag and drop](#drag-and-drop)
  - [From a terminal](#from-a-terminal)
  - [Options](#options)
  - [Output file](#output-file)
- [How OCR errors are fixed](#how-ocr-errors-are-fixed)
  - [General cleanup](#general-cleanup)
  - [Hiragana fixes](#hiragana-fixes)
  - [Katakana fixes](#katakana-fixes)
  - [Known limitations](#known-limitations)
- [Notes for editing the script](#notes-for-editing-the-script)

## Running the script

The script files are in `C:\Users\Trader\programs\Capture2Text`:

- `ocr_folder.cmd`: the file you run.
- `ocr_folder.ps1`: does the work. `ocr_folder.cmd` calls it.

### Drag and drop

Drag a folder of images onto `ocr_folder.cmd` in File Explorer. A window shows progress. When it says `Text saved to: ...`, press any key to close it.

### From a terminal

```
C:\Users\Trader\programs\Capture2Text\ocr_folder.cmd "D:\books\Japanese\fuzokujou"
```

With options:

```
C:\Users\Trader\programs\Capture2Text\ocr_folder.cmd "D:\books\Japanese\fuzokujou" -ScaleFactor 1.5 -Output "D:\books\fuzokujou.txt"
```

### Options

| Option | Default | What it does |
|---|---|---|
| `-Output "file.txt"` | `<folder name>_ocr.txt` next to the folder | Where to save the text. |
| `-Language English` | `Japanese` | OCR language. Run `Capture2Text_CLI.exe --show-languages` to list the choices. |
| `-Horizontal` | vertical text | Use for left-to-right text. Without it, the script expects vertical (top-to-bottom) text. |
| `-ScaleFactor 1.5` | `2.0` | How much each image is enlarged before reading (0.71 to 5.0). 2.0 worked best on full-page Kindle screenshots. |
| `-NoCleanup` | cleanup on | Keeps Capture2Text's raw output, with none of the fixes below and no check for unreadable lines. An image that can't be read at all still gets an error message. |

### Output file

- **Format:** one UTF-8 text file.
- **Order:** images are read in natural file-name order, the same order File Explorer uses when sorting by name, so `page2` comes before `page10`.
- **Content:** only the text read from the images. The script adds no file names, titles or separators. The one exception is an error message where something couldn't be read (see below).
- **Layout:** each image's text keeps the page's original line breaks. One line break separates one image's text from the next, so pages don't run together on one line. No blank line is added.
- **An image that can't be read:** its place in the file holds one line, `[OCR error: page3.png could not be read]`.
- **Part of an image that can't be read:** Capture2Text doesn't say when it fails on part of a page. It writes junk symbols instead, such as `. I"-' I.. _"|`. The script treats a line as unreadable when fewer than half of its characters are letters or digits, and replaces it with `[OCR error: part of page4.png could not be read]`. Several unreadable lines in a row get one message. A line of book punctuation alone, such as `……` or `「……」`, counts as text. `-NoCleanup` turns this check off, so junk lines stay as Capture2Text wrote them.
- **Summary in the window:** at the end, the window lists the images that couldn't be read at all and the images that had unreadable parts.
- **Supported images:** png, jpg, jpeg, bmp, gif, tif, tiff and webp.

## How OCR errors are fixed

The fixes run after OCR, on each image's text, in the order listed below.

### General cleanup

| Problem | Fix | Example |
|---|---|---|
| The comma `、` is read as the iteration mark `ヽ` | `ヽ` → `、` | `売春婦ヽ` → `売春婦、` |
| Spaces are inserted between Japanese characters | Remove spaces next to any Japanese character | `思 つ て` → `思って` |

### Hiragana fixes

Capture2Text often reads the small `っ` as a full-size `つ`.

| Rule | Example |
|---|---|
| Fixed list of common words | `もつと` → `もっと`, `ちよつと` → `ちょっと`, `やつぱり` → `やっぱり`, `ひつそり` → `ひっそり` |
| `つ` before `て` or `た`, when another Japanese character comes right before it, becomes `っ` | `なつて` → `なって`, `だつた` → `だった`, `持つて` → `持って` |
| `つ` before `ぱ ぴ ぷ ぺ ぽ`, when another Japanese character comes right before it, becomes `っ` | `空つぽ` → `空っぽ`, `素人つぽい` → `素人っぽい` |

What stays unchanged:

- **Word-initial `つ`:** a small `っ` can't start a word, so a `つ` after punctuation or at the start of a line is left alone (`「つて」`).
- **`かつて` ("formerly"):** kept when it starts a word or follows a particle (`は も が に を で と の へ や`), as in `私はかつて`. Inside a verb it's still fixed: `わかつて` → `わかって`, `向かつて` → `向かって`.
- **Other real `つ`:** words like `見つけて`, `ついている` and `しつこい` don't match any rule.

The word list covers: ちょっと, もっとも, もっと, ずっと, きっと, やっと, そっと, ほっと, じっと, さっき, やっぱり, いっぱい, すっかり, しっかり, がっかり, びっくり, はっきり, ゆっくり, まっすぐ, いったん, ひっそり, こっそり, うっかり, すっきり, おしっこ and っちゃ.

### Katakana fixes

#### Kanji read as lookalike katakana

These run first, so the small-`ッ` rule can then see the real letters.

| Kanji | Becomes | When | Example | Left alone |
|---|---|---|---|---|
| `ツ夕` / `ッ夕` | `ック` | after a katakana letter | `ショツ夕` → `ショック`, `マニアツ夕` → `マニアック` | |
| `卜` | `ト` | always, except in `占卜` | `ネツ卜` → `ネット`, `ソフ卜系` → `ソフト系` | `占卜` |
| `夕` | `タ` | next to katakana, and no kanji follows | `ス夕ツフ` → `スタッフ` | `夕方` |
| `工` `力` | `エ` `カ` | before katakana, and not after a kanji | `力ラダ` → `カラダ`, `チ工ツク` → `チェック` | `人工ダイヤ`, `ブランド力` |
| `工ステ` | `エステ` | always | `回春工ステ` → `回春エステ` | |
| `工` | `エ` | after katakana, and no kanji follows | `アタリマ工の` → `アタリマエの` | `ガス工事` |
| `口` | `ロ` | after katakana, or before katakana when not after a kanji | `本サ口` → `本サロ`, `口ボツ卜` → `ロボット` | `口コミ`, `口パク`, `口ベタ` |
| `二` `八` | `ニ` `ハ` | between two katakana letters | `フイ二ツシユ` → `フィニッシュ` | `二チーム`, `二ケ月` |
| `二` | `ニ` | before `ヤ ユ ヨ ャ ュ ョ` | `二ユース` → `ニュース` | |
| hiragana `べ` `ぺ` | katakana `ベ` `ペ` | before katakana (the two look the same) | `ぺ二バン` → `ペニバン` | `比べて`, `すべて` |

#### Small ャュョ and ァィェォ

The full-size letter is fixed only in combinations where it is almost never correct.

| Rule | Example |
|---|---|
| `ヤ ユ ヨ` after `キ シ チ ニ ヒ ミ リ ギ ジ ビ ピ` become `ャ ュ ョ` | `シヨン` → `ション`, `カジユアル` → `カジュアル` |
| `ユ` after `テ デ フ` becomes `ュ` | `プロデユース` → `プロデュース` |
| `ア` after `フ ヴ` becomes `ァ` | `フアッション` → `ファッション` |
| `イ` after `フ ヴ` becomes `ィ` | `フイニッシュ` → `フィニッシュ` |
| `イ` after `テ デ`, when followed by `ー ブ ング ック カル`, becomes `ィ` | `パーテイー` → `パーティー`, `ポジテイブ` → `ポジティブ` |
| `エ` after `チ シ ジ フ ヴ` becomes `ェ` | `チエック` → `チェック`, `シエア` → `シェア` |
| `オ` after `フ ヴ` becomes `ォ` | `フオーム` → `フォーム` |
| A small letter at the start of a word becomes full size | `ィメクラ` → `イメクラ`, `ァナル` → `アナル` |

`テイスト` and `ステイ` are left alone on purpose, because `テイ` is often correct.

#### Long-vowel mark read in place of the kanji 一

| Rule | Example |
|---|---|
| `ー` between kanji numbers, or before `日 月 年 人 歳 回 号 代`, becomes `一` | `二ー日` → `二一日` |
| `ー` that doesn't follow katakana and comes before a kanji number becomes `一` | `ー九八〇年` → `一九八〇年` |

Long vowels in katakana words (`スーパー`) and in hiragana (`すごーい`) are not affected.

#### Small ッ read as ツ

`ツ` becomes `ッ` when all of these are true:

- It comes after a katakana letter other than `ー`, `ン` or `ッ`. A small `ッ` can't follow those, so `スポーツカー` and `パンツ` stay correct.
- It comes before a katakana consonant (the カ, サ, タ and ハ rows and their voiced forms). A line break may sit between the two.

Examples: `ブラツク` → `ブラック`, `ネツト` → `ネット`, `リツパー` → `リッパー`, and `スポツ` + line break + `ト` → `スポッ` + line break + `ト`.

### Known limitations

- **`ツ夕` is assumed to mean `ック`.** Rare words with `ッタ`, like `バッター`, will come out wrong.
- **`キヨスク` becomes `キョスク`.** The `ヨ` rule can't tell this word apart.
- **`テイ` is often left unfixed.** It is only changed in the combinations listed above, so some words that should have `ティ` keep `テイ`.
- **Some `口` stay as kanji.** A `口` that starts a katakana word right after a kanji isn't changed.
- **The unreadable-line check is a guess.** A junk line made mostly of letters gets through, and a real line made mostly of symbols, such as `***` or `- - -`, is replaced with an error message.
- **The rules were tuned on one book (風俗嬢).** Other books may show new patterns.
- **Some mistakes aren't covered at all:**
  - small `ゃ ゅ ょ` in hiragana, such as `ちやん` → `ちゃん`
  - `ブ`/`プ` confusion, such as `オブション` → `オプション`
  - stray characters at line starts caused by Kindle highlights, such as `川` and `伽`
  - `ー` read in place of `一` outside numbers, such as `ー定` → `一定`

## Notes for editing the script

- **Encoding:** keep `ocr_folder.ps1` saved as UTF-8 with BOM. Windows PowerShell 5.1 misreads Japanese characters in a script without the BOM, and the rules would silently stop working.
- **Variable names:** in double-quoted PowerShell strings, write `${kana}` rather than `$kana` when Japanese text comes right after it. PowerShell allows Japanese characters in variable names, so `$kana二` would be read as one variable.
- **Japanese paths:** Capture2Text can't open image paths that contain Japanese characters. The script copies each image to a temporary folder with a plain name before reading it.
- **Failures:** Capture2Text exits with code 0 even when OCR fails, and writes `<Error>` as its output. The script treats empty output or `<Error>` as a failure. Unreadable lines are swapped for a placeholder before the kana fixes run, and the placeholder becomes the error message afterwards, so the fixes can't change a Japanese file name inside the message.
