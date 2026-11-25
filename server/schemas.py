"""What the browser sends. Passage numbers are 1-based, as in the terminal."""
from pydantic import BaseModel, Field


class Place(BaseModel):
    """The current book and passage as the browser knows them. If Page has moved the user since, the
    server refuses, so nothing is filed in the wrong place. passage is None without a file."""
    book_id: int | None = None
    passage: int | None = None


class Input(Place):
    text: str = Field(max_length=20_000)


class Next(Place):
    count: int = Field(1, ge=1, le=10)
    discuss: bool = True


class Move(Place):
    to: int = Field(ge=1)


class NewWord(Place):
    text: str = Field(max_length=200)   # a word or phrase selected in the passage


class Activity(BaseModel):
    draft: bool = False   # there is text in the message box
