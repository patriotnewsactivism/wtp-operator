"""Router tier: a table of phrase templates that fills slots, between the
instant grammar and the model planner.

``freefall.instant`` matches a fixed grammar and sends everything else to a
model. Most of what it sends is neither ambiguous nor multi-step: it is one
unambiguous gesture that carries a slot the grammar has no room for — a search
query, a site name, an address — or a shortcut the grammar only accepts in one
fixed phrasing. The router answers those with no model and no network:

    "google best pizza in chicago"  -> open "https://www.google.com/search?q=best+pizza+in+chicago"
    "search youtube for lo-fi"      -> open "https://www.youtube.com/results?search_query=lo-fi"
    "go to news.ycombinator.com"    -> open "https://news.ycombinator.com"
    "scroll to the top"             -> press cmd+up        (control+home on Windows)
    "close this tab"                -> press cmd+w         (browsers only)

A template is data: anchored patterns and a builder that turns the matched
groups into a :class:`freefall.instant.Intent`. Intents compile with the same
``instant.plan()`` the grammar uses, so every line the router emits goes through
the same ``LineParser`` validation and safety gate as any other command.

The router never guesses. A phrase that reads as more than one request
("google my boss and tell him I quit"), a slot that is empty or longer than an
``open`` line allows, or a shortcut whose app is unknown returns ``None`` and
falls through to the planner. Adding coverage means adding a row to
``TEMPLATES``, not editing a grammar.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote_plus

from freefall import instant as fi
from freefall.open_links import instant_link
from freefall.platforms import resolve_platform

# Longest query or address a slot accepts, and the longest URL an `open` line
# can carry: freefall refuses an open over 200 characters, so a query that
# would not fit goes to the planner instead of failing at the parser.
MAX_SLOT = 120
MAX_URL = 190
MAX_TEXT = 400

# Same politeness the grammar strips, so "please google cats" routes too.
_POLITE = re.compile(
    r"^(?:please\s+|hey\s+freefall[,\s]+|freefall[,\s]+|can you\s+|could you\s+|would you\s+)+", re.I
)
# A phrase with a second instruction in it is a task, not one gesture: it goes
# to the planner, never to a template that would swallow half of it.
_FOLLOW_ON = re.compile(
    r"\b(?:then|and\s+(?:tell|say|send|email|text|message|post|call|delete|remove|buy|pay|"
    r"order|book|open|close|type|click|search|google))\b|[;]",
    re.I,
)

# Where a search goes. {q} is the percent-encoded query.
_SEARCH_URLS = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "github": "https://github.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "maps": "https://www.google.com/maps/search/?api=1&query={q}",
}
_SITE = r"(?P<site>google\s+maps|google|youtube|wikipedia|amazon|github|reddit|maps)"
_WEB = {"google maps": "maps"}


class _Refuse(ValueError):
    """A template matched but its slot is unusable: fall through to the planner."""


@dataclass(frozen=True)
class Route:
    """One phrase understood as one gesture: which template read it, and the
    intent it compiled to."""

    template: str
    intent: fi.Intent


@dataclass(frozen=True)
class _Context:
    platform: str | None
    app: str | None

    @property
    def mod(self) -> str:
        """The primary shortcut modifier: cmd on macOS, control elsewhere."""
        return "cmd" if resolve_platform(self.platform) == "macos" else "control"


def _slot(value: str) -> str:
    """A query or address taken from a phrase, or _Refuse when unusable."""
    text = " ".join(value.strip().strip("\"'“”‘’").split())
    if not text or len(text) > MAX_SLOT or not text.isprintable():
        raise _Refuse("unusable slot")
    return text


def _open(url: str) -> fi.Intent:
    if len(url) > MAX_URL:
        raise _Refuse("address too long")
    return fi.Intent("open", text=url)


def _search(site: str, query: str) -> fi.Intent:
    key = _WEB.get(site, site)
    return _open(_SEARCH_URLS[key].format(q=quote_plus(_slot(query))))


def _web_search(match: re.Match[str], ctx: _Context) -> fi.Intent:
    return _search("google", match["query"])


def _site_search(match: re.Match[str], ctx: _Context) -> fi.Intent:
    return _search(match["site"], match["query"])


def _maps(match: re.Match[str], ctx: _Context) -> fi.Intent:
    return _search("maps", match["query"])


def _navigate(match: re.Match[str], ctx: _Context) -> fi.Intent:
    # Only a real host with a real TLD: "go to the settings" stays a task.
    link = instant_link(_slot(match["host"]))
    if link is None or not link.startswith("https://"):
        raise _Refuse("not a web address")
    return _open(link)


def _page_edge(match: re.Match[str], ctx: _Context) -> fi.Intent:
    if ctx.mod == "cmd":
        return fi.Intent("press", keys=("cmd", "up" if match["where"] == "top" else "down"))
    return fi.Intent("press", keys=("control", "home" if match["where"] == "top" else "end"))


def _chord(*keys: str) -> Callable[[re.Match[str], _Context], fi.Intent]:
    """A fixed chord, with "{mod}" replaced by the platform's modifier."""

    def build(match: re.Match[str], ctx: _Context) -> fi.Intent:
        return fi.Intent("press", keys=tuple(ctx.mod if key == "{mod}" else key for key in keys))

    return build


def _clipboard(match: re.Match[str], ctx: _Context) -> fi.Intent:
    return fi.Intent("press", keys=(ctx.mod, {"copy": "c", "cut": "x", "paste": "v"}[match["verb"]]))


def _screenshot(match: re.Match[str], ctx: _Context) -> fi.Intent:
    # The Windows screenshot chord uses the Windows key, which the command
    # grammar has no modifier for; there the phrase stays a task.
    if ctx.mod != "cmd":
        raise _Refuse("no screenshot shortcut on this platform")
    return fi.Intent("press", keys=("cmd", "shift", "3"))


@dataclass(frozen=True)
class Template:
    """One phrase shape: anchored patterns and the intent they compile to.

    Templates are tried in order, so a specific reading (the top of the page)
    comes before a general one (an address after "go to"). ``browser_only``
    templates match only when the app input goes to is a known browser, the
    same rule the grammar applies to its own browser shortcuts.
    """

    name: str
    patterns: tuple[re.Pattern[str], ...]
    build: Callable[[re.Match[str], _Context], fi.Intent]
    browser_only: bool = False
    description: str = ""


def _patterns(*sources: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(source, re.I) for source in sources)


TEMPLATES: tuple[Template, ...] = (
    Template(
        "page_edge",
        _patterns(
            r"(?:scroll|go|jump|get|take\s+me)\s+(?:all\s+the\s+way\s+)?(?:back\s+)?to\s+the\s+"
            r"(?P<where>top|bottom)(?:\s+of\s+(?:the|this)\s+page)?",
            r"(?:go\s+)?back\s+to\s+the\s+(?P<where>top|bottom)",
            r"jump\s+to\s+the\s+(?P<where>top|bottom)\s+of\s+(?:the|this)\s+page",
        ),
        _page_edge,
        description="scroll to the top or the bottom of the page",
    ),
    Template(
        "maps",
        _patterns(
            r"google\s+maps\s+(?P<query>.+)",
            r"(?:directions|route)\s+to\s+(?P<query>.+)",
            r"(?:map|maps)\s+(?:of\s+)?(?P<query>.+)",
            r"show\s+me\s+(?:a\s+)?map\s+of\s+(?P<query>.+)",
        ),
        _maps,
        description="open a place or a route on the map",
    ),
    Template(
        "site_search",
        _patterns(
            rf"search\s+{_SITE}\s+for\s+(?P<query>.+)",
            rf"(?:search|find|look\s+up)\s+(?:for\s+)?(?P<query>.+?)\s+(?:on|in)\s+{_SITE}",
        ),
        _site_search,
        description="search one known site for a phrase",
    ),
    Template(
        "web_search",
        _patterns(
            r"google\s+(?P<query>.+)",
            r"(?:search|look\s+up)\s+(?:the\s+)?(?:web|internet|online)\s+for\s+(?P<query>.+)",
            r"search\s+for\s+(?P<query>.+)",
        ),
        _web_search,
        description="search the web for a phrase",
    ),
    Template(
        "navigate",
        _patterns(
            r"(?:go|take\s+me|navigate)\s+to\s+(?P<host>\S+)",
            r"(?:pull\s+up|visit)\s+(?P<host>\S+)",
        ),
        _navigate,
        description="open a web address",
    ),
    Template(
        "select_all",
        _patterns(r"select\s+all(?:\s+(?:of\s+)?(?:the\s+)?(?:text|content|it))?"),
        _chord("{mod}", "a"),
        description="select everything",
    ),
    Template(
        "clipboard",
        _patterns(r"(?P<verb>copy|cut|paste)(?:\s+(?:that|it|this|the\s+text|the\s+selection))?"),
        _clipboard,
        description="copy, cut or paste",
    ),
    Template(
        "save",
        _patterns(r"save(?:\s+(?:this|the\s+file|the\s+document))?"),
        _chord("{mod}", "s"),
        description="save",
    ),
    Template(
        "print",
        _patterns(r"print(?:\s+(?:this|the\s+page))?"),
        _chord("{mod}", "p"),
        description="print",
    ),
    Template(
        "new_window",
        _patterns(r"(?:open\s+)?(?:a\s+)?new\s+window"),
        _chord("{mod}", "n"),
        description="open a new window",
    ),
    Template(
        "address_bar",
        _patterns(r"(?:go\s+to\s+|focus\s+|open\s+)?(?:the\s+)?(?:address|url|location)\s+bar"),
        _chord("{mod}", "l"),
        browser_only=True,
        description="focus the address bar",
    ),
    Template(
        "close_tab",
        _patterns(r"close\s+(?:this|the|that)\s+tab"),
        _chord("{mod}", "w"),
        browser_only=True,
        description="close the current tab",
    ),
    Template(
        "screenshot",
        _patterns(r"(?:take\s+)?(?:a\s+)?screenshot(?:\s+of\s+(?:the\s+screen|this|that))?"),
        _screenshot,
        description="take a screenshot",
    ),
)


class Router:
    """Match a phrase against the template table; None means send it to the planner."""

    def __init__(self, templates: tuple[Template, ...] = TEMPLATES) -> None:
        self.templates = templates

    def route(self, text: str, *, platform: str | None = None, app: str | None = None) -> Route | None:
        """The route for ``text``, or None when no template reads it safely.

        ``platform`` picks the shortcut modifier (None: this machine's OS) and
        ``app`` gates the browser-only templates, exactly as the grammar does.
        Slots come from the lowercased phrase, so a query keeps no capitals.
        """
        if not isinstance(text, str):
            return None
        phrase = text.strip()
        if not phrase or "\n" in phrase or len(phrase) > MAX_TEXT:
            return None
        phrase = _POLITE.sub("", phrase).strip().rstrip(" .!?").strip()
        if not phrase or _FOLLOW_ON.search(phrase):
            return None
        lowered = unicodedata.normalize("NFC", phrase).lower()
        context = _Context(platform=platform, app=app)
        for template in self.templates:
            if template.browser_only and not fi.is_browser(app):
                continue
            for pattern in template.patterns:
                match = pattern.fullmatch(lowered)
                if match is None:
                    continue
                try:
                    return Route(template.name, template.build(match, context))
                except _Refuse:
                    # The phrase is this shape but its slot is not usable.
                    return None
        return None


def route(text: str, *, platform: str | None = None, app: str | None = None) -> Route | None:
    """One-shot convenience wrapper around :meth:`Router.route`."""
    return Router().route(text, platform=platform, app=app)


__all__ = ["Route", "Router", "Template", "TEMPLATES", "route"]
