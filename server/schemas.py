"""What the browser sends. Passage numbers are 1-based, as in the terminal."""
from typing import Literal

from pydantic import BaseModel, Field


class Place(BaseModel):
    """The current book and passage as the browser knows them. If Page has moved the user since, the
    server refuses, so nothing is filed in the wrong place. passage is None without a file."""
    book_id: int | None = None
    passage: int | None = None


class Input(Place):
    text: str = Field(max_length=20_000)


class NewNote(Place):
    """One of the user's own notes, for the current passage."""
    text: str = Field(max_length=20_000)


class Next(Place):
    count: int = Field(1, ge=1, le=10)
    discuss: bool = True


class Move(Place):
    to: int = Field(ge=1)


class Chosen(BaseModel):
    word: str = Field(min_length=1, max_length=50)    # dictionary form
    form: str = Field(min_length=1, max_length=50)    # as it appears in the passage


class NewWord(Place):
    """A selection to save. kind None: as /addwords does. Japanese: "phrase" saves text as it is;
    "words" saves the words checked in the list."""
    text: str = Field("", max_length=200)
    kind: Literal["phrase", "words"] | None = None
    words: list[Chosen] = Field([], max_length=40)


class NewBook(BaseModel):
    """A book for the Library. file: the name of a file in the books folder; None for a paper book."""
    title: str = Field(min_length=1, max_length=200)
    author: str = Field("", max_length=200)
    file: str | None = Field(None, max_length=255)
    start: bool = True   # make it the current book


class Activity(BaseModel):
    draft: bool = False   # there is text in the message box
