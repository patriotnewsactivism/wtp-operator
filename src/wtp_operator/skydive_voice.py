"""Speak a skydive result back in one short sentence.

The desk is voice-first, so every result needs a spoken form: what the request
was understood as, or why it could not be understood. The sentences are built
here instead of in the browser so they are unit-tested with the rest of the
engine and can be reused by the CLI.

    "google best pizza in chicago"  -> "Searching Google for best pizza in chicago."
    "scroll to the top"             -> "Scrolling to the top of the page."
    "scroll down"                   -> "Scrolling down."
    "summarize my inbox"            -> "I don't know that one yet, and no model is set up on this desk."

A sentence is read from the first command line the result carries, so it always
describes what will actually run rather than re-parsing the phrase.
"""
from __future__ import annotations

import shlex
from urllib.parse import parse_qs, urlsplit

from wtp_operator.skydive import SkydiveResult

# A spoken query is cut short; the card still shows all of it.
MAX_SPOKEN_QUERY = 60

# A press chord, read as the thing it does rather than the keys it sends.
_CHORDS: dict[tuple[str, ...], str] = {
    ("a",): "Selecting everything",
    ("c",): "Copying",
    ("x",): "Cutting",
    ("v",): "Pasting",
    ("s",): "Saving",
    ("p",): "Printing",
    ("n",): "Opening a new window",
    ("l",): "Focusing the address bar",
    ("w",): "Closing the tab",
}
_MODIFIERS = {"cmd", "command", "control", "ctrl", "alt", "option", "shift"}

# A search result, said as the search instead of the URL.
# (marker in host+path, what it is called, the query parameter, the verb)
_SEARCHES = (
    ("google.com/maps/search", "the map", "query", "Opening"),
    ("google.com/search", "Google", "q", "Searching"),
    ("youtube.com/results", "YouTube", "search_query", "Searching"),
    ("en.wikipedia.org/w/index.php", "Wikipedia", "search", "Searching"),
    ("amazon.com/s", "Amazon", "k", "Searching"),
    ("github.com/search", "GitHub", "q", "Searching"),
    ("reddit.com/search", "Reddit", "q", "Searching"),
)


def spoken_summary(
    result: SkydiveResult, *, provider: str | None = None
) -> str:
    """One sentence for ``result``: what the desk understood and will do."""
    if result.mode == "error":
        detail = (result.error or "something went wrong").rstrip(".")
        return f"That didn't work: {detail}."
    if result.mode == "needs_model":
        if provider:
            return "I asked the model and it had no command for that."
        return "I don't know that one yet, and no model is set up on this desk."
    lines = result.executed or result.lines
    if not lines:
        return "Nothing to run."
    sentence = _line_sentence(lines[0])
    extra = len(lines) - 1
    if result.mode == "planned":
        count = len(lines)
        plural = "" if count == 1 else "s"
        return f"The plan has {count} command{plural}: {sentence[0].lower()}{sentence[1:]}."
    if extra:
        plural = "" if extra == 1 else "s"
        return f"{sentence}, then {extra} more command{plural}."
    return f"{sentence}."


def spoken_for_tier(mode: str, *, provider: bool) -> str:
    """What the desk says the moment the tier is known, before any planning.

    Empty for a local tier: the command lines arrive in the same instant, so the
    desk speaks the real sentence once instead of announcing and repeating it.
    """
    if mode == "needs_model":
        if provider:
            return "Thinking about that."
        return "I don't know that one yet, and no model is set up on this desk."
    return ""


def _short(text: str) -> str:
    clean = " ".join(text.split())
    if len(clean) <= MAX_SPOKEN_QUERY:
        return clean
    return clean[:MAX_SPOKEN_QUERY].rsplit(" ", 1)[0] + " and more"


def _open_sentence(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.lower()
    target = f"{host}{parts.path}"
    for marker, site, param, verb in _SEARCHES:
        if marker in target:
            query = parse_qs(parts.query).get(param, [""])[0].strip()
            return f"{verb} {site} for {_short(query)}" if query else f"{verb} {site}"
    return f"Opening {host or url}"


def _press_sentence(chord: str) -> str:
    parts = [part for part in chord.lower().split("+") if part]
    keys = tuple(part for part in parts if part not in _MODIFIERS)
    has_modifier = len(keys) != len(parts)
    if keys in (("up",), ("home",), ("down",), ("end",)):
        edge = "top" if keys in (("up",), ("home",)) else "bottom"
        return (
            f"Scrolling to the {edge} of the page"
            if has_modifier
            else f"Pressing the {keys[0]} key"
        )
    # Shift+3 with another modifier is the screenshot chord; shift+3 alone types "#".
    if keys == ("3",) and "shift" in parts and has_modifier:
        return "Taking a screenshot"
    return _CHORDS.get(keys, f"Pressing {chord.replace('+', ' plus ')}")


def _line_sentence(line: str) -> str:
    try:
        words = shlex.split(line)
    except ValueError:
        return "Running that"
    if not words:
        return "Nothing to run"
    verb, args = words[0], words[1:]
    if verb == "open" and args:
        return _open_sentence(args[0])
    if verb == "scroll" and len(args) >= 4:
        try:
            dx, dy = int(args[2]), int(args[3])
        except ValueError:
            return "Scrolling"
        if dy > 0:
            return "Scrolling down"
        if dy < 0:
            return "Scrolling up"
        if dx > 0:
            return "Scrolling right"
        if dx < 0:
            return "Scrolling left"
        return "Scrolling"
    if verb == "click":
        return "Clicking"
    if verb == "double":
        return "Double-clicking"
    if verb == "type" and args:
        return f'Typing "{_short(args[0])}"'
    if verb == "say" and args:
        return f'Saying "{_short(args[0])}"'
    if verb == "press" and args:
        return _press_sentence(args[0])
    if verb == "move":
        return "Moving the pointer"
    if verb == "wait":
        return "Waiting"
    return f"Running {verb.replace('_', ' ')}"


__all__ = ["spoken_for_tier", "spoken_summary"]
