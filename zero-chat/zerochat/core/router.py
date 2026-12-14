import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .util import norm

Handler = Callable[..., Awaitable[None]]


@dataclass(eq=False)
class Command:
    names: tuple[tuple[str, ...], ...]
    handler: Handler
    key: str
    section: "Router"
    rank: int = 0
    need_prefix: bool = False
    scope: str = "any"  # any | chat | group | private
    owner_only: bool = False
    pattern: re.Pattern | None = None
    number: int = 0
    title: str = ""


class Router:
    def __init__(self, key: str, title: str, *aliases: str):
        self.key = key
        self.title = title
        self.aliases = aliases
        self.commands: list[Command] = []
        self.number = 0

    def cmd(
        self,
        *names: str,
        key: str | None = None,
        rank: int = 0,
        need_prefix: bool = False,
        scope: str = "any",
        owner_only: bool = False,
        title: str = "",
    ):
        phrases = tuple(dict.fromkeys(tuple(norm(n).lstrip("!").split()) for n in names))

        def deco(func: Handler) -> Handler:
            self.commands.append(
                Command(
                    names=phrases,
                    handler=func,
                    key=norm(key or names[0].lstrip("+-~*^!")),
                    section=self,
                    rank=rank,
                    need_prefix=need_prefix,
                    scope=scope,
                    owner_only=owner_only,
                    title=title,
                )
            )
            return func

        return deco

    def regex(self, pattern: str, *, key: str, rank: int = 0, scope: str = "chat"):
        compiled = re.compile(pattern, re.I | re.S)

        def deco(func: Handler) -> Handler:
            self.commands.append(Command((), func, norm(key), self, rank=rank, scope=scope, pattern=compiled))
            return func

        return deco


@dataclass
class Parsed:
    text: str
    body: str
    prefixed: bool
    bangs: int
    tokens: list[tuple[str, int, int]] = field(default_factory=list)


CALL_RE: re.Pattern | None = None
_TRAIL = ".,:;!?…"


def compile_call_words(words: tuple[str, ...]) -> None:
    global CALL_RE
    alt = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    CALL_RE = re.compile(rf"^(?:{alt})\b[,:]?\s+", re.I)


def parse(text: str, bot_username: str = "") -> Parsed:
    s = text.strip()
    prefixed = False
    bangs = 0
    if CALL_RE is not None:
        m = CALL_RE.match(s)
        if m:
            s = s[m.end() :]
            prefixed = True
            bangs = 1
    m = re.match(r"^[!./]+", s)
    if m and len(m.group()) < len(s):
        lead = m.group()
        s = s[m.end() :]
        prefixed = True
        bangs = max(bangs, lead.count("!"), 1 if "/" in lead or "." in lead else 0)
    tokens = [(t.group(), t.start(), t.end()) for t in re.finditer(r"\S+", s)]
    if tokens and prefixed and "@" in tokens[0][0] and not tokens[0][0].startswith("@"):
        word, start, end = tokens[0]
        tail = word.split("@", 1)[1].lower()
        if not bot_username or tail == bot_username.lower():
            tokens[0] = (word.split("@", 1)[0], start, start + len(word.split("@", 1)[0]))
    return Parsed(text=text, body=s, prefixed=prefixed, bangs=bangs, tokens=tokens)


def _clean(token: str) -> str:
    t = norm(token)
    while t and t[-1] in _TRAIL and len(t) > 1:
        t = t[:-1]
    return t


class Registry:
    def __init__(self) -> None:
        self.routers: list[Router] = []
        self.commands: list[Command] = []
        self._index: dict[str, list[tuple[tuple[str, ...], Command]]] = {}
        self._patterns: list[Command] = []
        self.by_key: dict[str, Command] = {}
        self.sections: dict[str, Router] = {}
        self.numbers: dict[int, str] = {}

    def add(self, router: Router) -> None:
        self.routers.append(router)
        router.number = len(self.routers)
        self.sections[router.key] = router
        for alias in router.aliases:
            self.sections[norm(alias)] = router
        for command in router.commands:
            self.commands.append(command)
            if command.pattern is not None:
                self._patterns.append(command)
            for phrase in command.names:
                self._index.setdefault(phrase[0], []).append((phrase, command))
            self.by_key.setdefault(command.key, command)
        for bucket in self._index.values():
            bucket.sort(key=lambda item: -len(item[0]))

    def finish(self) -> None:
        n = len(self.routers)
        seen: set[str] = set()
        for command in self.commands:
            if command.key in seen:
                continue
            seen.add(command.key)
            n += 1
            command.number = n
            self.numbers[n] = command.key
        for command in self.commands:
            command.number = self.by_key[command.key].number

    def match(self, parsed: Parsed) -> tuple[Command, int, re.Match | None] | None:
        toks = [_clean(t[0]) for t in parsed.tokens[:4]]
        if toks:
            for phrase, command in self._index.get(toks[0], ()):
                n = len(phrase)
                if tuple(toks[:n]) == phrase:
                    return command, n, None
        if parsed.body:
            first_line = parsed.body.split("\n", 1)[0]
            for command in self._patterns:
                m = command.pattern.fullmatch(first_line.strip())
                if m:
                    return command, 0, m
        return None

    def lookup(self, word: str) -> Command | Router | None:
        word = norm(word.strip())
        if word.isdigit():
            word = self.numbers.get(int(word), word)
        if word in self.by_key:
            return self.by_key[word]
        if word in self.sections:
            return self.sections[word]
        for command in self.commands:
            if any(" ".join(p).lstrip("+-~*^") == word for p in command.names):
                return command
        return None
