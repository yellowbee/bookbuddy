"""Japanese words and phrases (see japanese_processing.md, section 6): SudachiPy splits text into words,
and jamdict looks them up in JMdict, an offline Japanese-English dictionary. The model only says what
an entry means in its passage. book_buddy imports this only when Japanese text comes up."""
import json
import re
import threading

_lock = threading.Lock()   # Sudachi's tokenizer isn't safe to share between threads
_tokenizer = None
_local = threading.local()   # jamdict's database connection works only in the thread that made it

JAPANESE = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿]")   # kana and kanji
SENTENCE_END = "。！？!?\n"
MINOR = {"助詞", "助動詞"}            # particles and endings: rarely worth an entry
SKIP = {"補助記号", "空白"}           # punctuation and spaces: never listed
POS = {"名詞": "noun", "代名詞": "pronoun", "動詞": "verb", "形容詞": "adjective",
       "形状詞": "na-adjective", "副詞": "adverb", "連体詞": "adnominal", "接続詞": "conjunction",
       "感動詞": "interjection", "助詞": "particle", "助動詞": "auxiliary", "接頭辞": "prefix",
       "接尾辞": "suffix"}
SENSES_SHOWN = 4   # dictionary senses kept in an entry


def is_japanese(text):
    return bool(JAPANESE.search(text))


def hiragana(text):
    """Katakana to hiragana (Sudachi gives readings in katakana); other characters stay."""
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)


def _tok():
    global _tokenizer
    if _tokenizer is None:
        from sudachipy import Dictionary
        _tokenizer = Dictionary().tokenizer()
    return _tokenizer


def _entries(word):
    """JMdict entries written exactly like word, in kanji or in kana."""
    if not hasattr(_local, "jamdict"):
        from jamdict import Jamdict
        _local.jamdict = Jamdict()
    found = _local.jamdict.lookup(word, strict_lookup=True, lookup_chars=False, lookup_ne=False).entries
    return [e for e in found if word in [k.text for k in e.kanji_forms] + [k.text for k in e.kana_forms]]


def sentence_around(passage, start, end):
    """(start, end) of the sentence in passage that contains passage[start:end]."""
    before = max(passage.rfind(c, 0, start) for c in SENTENCE_END) + 1
    after = [i for i in (passage.find(c, end) for c in SENTENCE_END) if i >= 0]
    return before, (min(after) + 1 if after else len(passage))


def split(text, passage=""):
    """Sudachi's pieces of text: text form, dictionary form, reading of the text form (hiragana) and
    part of speech. If the text is in the passage, it's split as part of its sentence, which gives
    better readings and boundaries."""
    with _lock:
        tok = _tok()
        found = None
        at = passage.find(text) if passage and text else -1
        if at >= 0:
            start, end = sentence_around(passage, at, at + len(text))
            lo, hi = at - start, at - start + len(text)
            inside = [m for m in tok.tokenize(passage[start:end]) if m.begin() >= lo and m.end() <= hi]
            if "".join(m.surface() for m in inside) == text:   # the selection ends between pieces
                found = inside
        if found is None:
            found = tok.tokenize(text)
        return [{"text": m.surface(), "word": m.dictionary_form(), "reading": hiragana(m.reading_form()),
                 "pos": m.part_of_speech()[0]} for m in found]


def _content(pieces):
    return [p for p in pieces if p["pos"] not in SKIP]


def _best_entry(word, reading=""):
    """The JMdict entry for word; with several, the one whose reading starts like the text form's."""
    found = _entries(word)
    for e in found if reading else []:
        if any(k.text.startswith(reading) or reading.startswith(k.text) for k in e.kana_forms):
            return e
    return found[0] if found else None


def _furigana(word, entry, reading=""):
    """The reading of word in hiragana: from its JMdict entry if it has one, else from Sudachi."""
    if entry and entry.kana_forms:
        kana = [k.text for k in entry.kana_forms]
        return next((k for k in kana if reading and (k.startswith(reading) or reading.startswith(k))), kana[0])
    return "".join(p["reading"] for p in split(word))


JMDICT_POS = [("noun", "noun"), ("adjectival noun", "na-adjective"), ("adjective (keiyoushi)", "adjective"),
              ("adverb", "adverb"), ("expression", "expression"), ("pronoun", "pronoun"),
              ("conjunction", "conjunction"), ("interjection", "interjection"), ("prefix", "prefix"),
              ("suffix", "suffix"), ("particle", "particle"), ("auxiliary", "auxiliary")]


def _pos(word, entry=None):
    """A word's part of speech in English: from JMdict if it has the word, else from Sudachi's last
    piece (灯台守: 灯台 + 守, a noun)."""
    first = entry.senses[0].pos[0] if entry and entry.senses and entry.senses[0].pos else ""
    for start, label in JMDICT_POS:   # "noun or participle which takes ... suru" is a noun
        if first.startswith(start):
            return label
    if "verb" in first:   # "Ichidan verb", "Godan verb with 'ru' ending", ...
        return "verb"
    pieces = _content(split(word))
    return POS.get(pieces[-1]["pos"], "word") if pieces else "word"


# ---------- Aozora Bunko files (4.4) ----------
AOZORA_HEADING = re.compile(r"［＃「([^」]+)」は(大|中|小)見出し］")
AOZORA_NOTE = re.compile(r"※?［＃[^］]*］")   # editor's notes; ※ marks a character the note describes


def clean_aozora(text, heading_mark, separator):
    """An Aozora Bunko text without its markup: the title block, the notes on symbols and the
    colophon (底本：...) go, and so do ruby readings 《…》, ｜ and editor's notes ［＃…］. Headings
    marked as such (［＃「一」は中見出し］) become heading_mark lines, a 大見出し part joined to its
    chapters with separator. One paragraph per line, as in the file."""
    lines = text.replace("\r\n", "\n").split("\n")
    dashes = [i for i, line in enumerate(lines[:80]) if re.fullmatch(r"-{20,}", line.strip())]
    if len(dashes) >= 2:   # title and author, then a block explaining the symbols, between dashes
        lines = lines[dashes[1] + 1:]
    end = next((i for i, line in enumerate(lines) if line.startswith("底本：")), len(lines))
    out, part = [], ""
    for line in lines[:end]:
        m = AOZORA_HEADING.search(line)
        plain = AOZORA_NOTE.sub("", re.sub(r"《[^》]*》", "", line)).replace("｜", "").strip()
        if m:
            title = plain or m.group(1)
            if m.group(2) == "大":
                part = title
                out.append(heading_mark + title)
            else:
                out.append(heading_mark + (f"{part}{separator}{title}" if part else title))
        elif plain:
            out.append(plain)
    return "\n".join(out)


# ---------- finding saved entries (6.1) ----------
def find_saved(text, passage, rows):
    """The saved entries (rows of words_data) that a selection finds: first the selection as a
    phrase, exactly as it is; if that isn't saved, each of its words, by dictionary form or text form."""
    text = text.strip()
    hits = [r for r in rows if text in (r["word"], r.get("form"))]
    if hits:
        return hits
    pieces = [p for p in split(text, passage) if p["pos"] not in SKIP]
    forms = set()
    for i in range(len(pieces)):
        for j in range(i + 1, min(i + 4, len(pieces)) + 1):   # also words of several pieces (灯台守)
            run = pieces[i:j]
            forms.add("".join(p["text"] for p in run))
            forms.add("".join(p["text"] for p in run[:-1]) + run[-1]["word"])
    return [r for r in rows if r["word"] in forms or (r.get("form") or r["word"]) in forms]


# ---------- the words to choose from (6.2) ----------
def words_to_save(text, passage):
    """The words of a selection, for the Save as words list: each piece with its dictionary form and
    the reading of that, whether it's a particle or ending, and, before it, any longer JMdict word
    that starts there (灯台守 from 灯台 + 守)."""
    pieces = _content(split(text, passage))
    out = []
    for i, p in enumerate(pieces):
        for n in (3, 2):   # longer dictionary words first
            run = pieces[i:i + n]
            if len(run) < n or run[0]["pos"] in MINOR or run[-1]["pos"] in MINOR:
                continue
            surface = "".join(q["text"] for q in run)
            word = "".join(q["text"] for q in run[:-1]) + run[-1]["word"]
            for w in dict.fromkeys((word, surface)):
                entry = _best_entry(w)
                if entry:
                    out.append({"text": surface, "word": w, "reading": _furigana(w, entry),
                                "pos": _pos(w, entry), "minor": False, "joined": True})
                    break
        entry = None if p["pos"] in MINOR else _best_entry(p["word"], p["reading"])
        out.append({"text": p["text"], "word": p["word"],
                    "reading": p["reading"] if p["pos"] in MINOR else _furigana(p["word"], entry, p["reading"]),
                    "pos": _pos(p["word"], entry) if entry else POS.get(p["pos"], "word"),
                    "minor": p["pos"] in MINOR, "joined": False})
    return out


def typed_entry(text, passage):
    """For typed /addwords: a single word (with particles or endings at most) is saved as a word, in its
    dictionary form; anything longer as a phrase."""
    pieces = _content(split(text, passage))
    main = [p for p in pieces if p["pos"] not in MINOR]
    if len(main) == 1 and pieces[0] is main[0]:
        return {"word": main[0]["word"], "form": main[0]["text"], "kind": "word"}
    return {"word": text, "form": text, "kind": "phrase"}


# ---------- explaining an entry (6.3, 6.4, 6.5.4) ----------
def explain(word, form, kind, passage, ask, options):
    """The notes for a saved word or phrase. The reading and dictionary meanings come from JMdict; the
    model, called with ask(prompt, format=..., options=...), says which sense is meant in the passage
    and what it means there. Words get furigana, phrases don't; no verb gets a conjugation.
    Returns the notes as text, for instance:
        (みあげる, verb) to look up at; to raise one's eyes
        In this passage: Tomas looks up at the lighthouse.
        Other senses: 2. to look up to; to admire; to respect"""
    is_word = kind == "word"
    form = form or word
    reading = "".join(p["reading"] for p in split(form, passage)) if is_word else ""
    entry = _best_entry(word, reading)
    senses = ["; ".join(g.text for g in s.gloss) for s in entry.senses][:SENSES_SHOWN] if entry else []
    furigana = _furigana(word, entry, reading) if is_word else ""
    at = passage.find(form)
    sentence = passage[slice(*sentence_around(passage, at, at + len(form)))].strip() if at >= 0 else ""

    sense, meaning, here = 1, senses[0] if senses else "", ""
    if sentence or not senses:   # the dictionary alone is enough if there's no passage to read
        what = "word" if is_word else "phrase"
        lines = [f"A reader learning Japanese saved a {what} while reading a book in Japanese.", "",
                 f"{what.capitalize()}: {word}" + (f" (read {furigana})" if furigana and furigana != word else "")]
        if sentence:
            lines.append(f"In the passage it appears as \"{form}\", in this sentence: {sentence}")
        if senses:
            lines += ["", "Dictionary senses:"] + [f"{i}. {s}" for i, s in enumerate(senses, 1)]
        lines += ["", "Return JSON:"]
        props = {}
        if senses:
            lines.append("- sense: the number of the dictionary sense used in the passage. Prefer the plain, "
                         "literal sense unless the passage clearly means a figurative one.")
            props["sense"] = {"type": "integer"}
        else:
            lines.append(f"- meaning: in English, 1-2 sentences: what the {what} means, and whether it is "
                         "idiomatic, archaic, slang or formal (only if it is).")
            props["meaning"] = {"type": "string"}
        if sentence:
            lines.append("- in_passage: in English, 1-2 sentences: what it means in this passage. Say only "
                         "what the text shows; don't guess at feelings or reasons it doesn't state.")
            props["in_passage"] = {"type": "string"}
            lines += ["", "PASSAGE:", passage]
        info = json.loads(ask("\n".join(lines), format={"type": "object", "properties": props,
                                                        "required": list(props)}, options=options))
        if senses and isinstance(info.get("sense"), int) and 1 <= info["sense"] <= len(senses):
            sense = info["sense"]
        meaning = senses[sense - 1] if senses else str(info.get("meaning", "")).strip()
        here = str(info.get("in_passage", "")).strip()

    label = _pos(word, entry) if is_word else "phrase"
    head = f"({furigana}, {label})" if furigana and furigana != word else f"({label})"
    notes = [f"{head} {meaning}".rstrip()]
    if here:
        notes.append(f"In this passage: {here}")
    others = [f"{i}. {s}" for i, s in enumerate(senses, 1) if i != sense]
    if others:
        notes.append("Other senses: " + " ".join(others))
    if not meaning and not here:
        raise ValueError("the model returned no explanation")
    return "\n".join(notes)
