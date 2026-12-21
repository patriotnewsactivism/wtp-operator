"""Wire messages for a single interactive desktop session."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

VERSION = 1
MAX_FRAME = 1_000_000
MAX_CONTROL = 32_768

# Binary frames from the agent are: 32-byte session id + tag + payload.
# Screen frames use the JPEG tag (0xFFD8) and go straight to an image;
# audio frames use AUDIO_TAG, then a little-endian sample rate, then PCM.
AUDIO_TAG = b"AUD1"
AUDIO_RATE = 16_000


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Point(Message):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    display: int = Field(ge=0, le=63)


class Move(Point):
    type: Literal["move"]


class Button(Point):
    type: Literal["button"]
    button: Literal["left", "right", "middle"]
    down: bool


class Scroll(Point):
    type: Literal["scroll"]
    vertical: int = Field(default=0, ge=-1200, le=1200)
    horizontal: int = Field(default=0, ge=-1200, le=1200)


class Key(Message):
    type: Literal["key"]
    code: str = Field(pattern=r"^[A-Za-z0-9]{1,24}$")
    down: bool
    repeat: bool = False


class Display(Message):
    type: Literal["display"]
    display: int = Field(ge=0, le=63)


class Text(Message):
    type: Literal["text", "command"]
    text: str = Field(min_length=1, max_length=2000)


class Approval(Message):
    type: Literal["approval"]
    id: str = Field(min_length=1, max_length=36)
    approved: bool


class Note(Message):
    type: Literal["note"]
    project: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    text: str = Field(min_length=1, max_length=2000)


class Reset(Message):
    type: Literal["release", "cancel"]


INPUT = TypeAdapter(Annotated[
    Move | Button | Scroll | Key | Display | Text | Approval | Reset | Note,
    Field(discriminator="type"),
])


class Status(Message):
    type: Literal["desktop"]
    status: Literal["ready", "locked", "unavailable"]
    displays: int = Field(ge=0, le=64)
    display: int = Field(ge=0, le=63)


class Event(Message):
    type: Literal["progress", "result", "error", "approval", "note_saved", "note_error"]
    message: str = Field(max_length=2000)
    id: str = Field(default="", max_length=36)


OUTPUT = TypeAdapter(Annotated[Status | Event, Field(discriminator="type")])
