"""A tiny HTML tree with a small CSS selector subset, on top of the standard library.

Enough for scraping known markup without a third-party parser. Supported selectors: groups
separated by commas, the descendant combinator (whitespace), and compound selectors made of
an optional tag (or ``*``), ``#id``, ``.class`` and ``[attr]``, ``[attr=v]``, ``[attr*=v]``,
``[attr^=v]`` (values quoted with ' or "). Nothing else (no ``>``, no pseudo-classes).
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track"}
    | {"wbr"}
)
_RAW_TEXT = frozenset({"script", "style", "noscript", "template"})
# <p> and <li> close an open sibling of the same kind, as browsers do.
_SELF_CLOSING_SIBLINGS = frozenset({"p", "li"})
_COMPOUND_PART = re.compile(
    r"#(?P<id>[\w-]+)"
    r"|\.(?P<cls>[\w-]+)"
    r"|\[\s*(?P<attr>[\w:-]+)\s*(?:(?P<op>[*^]?=)\s*(?:\"(?P<dq>[^\"]*)\"|'(?P<sq>[^']*)'|(?P<bare>[^\]\s]+))\s*)?\]"
)
_TAG_PREFIX = re.compile(r"^(?P<tag>\*|[a-zA-Z][\w-]*)?")
_COMPOUND_SPLIT = re.compile(r"(?:[^\s\[]|\[[^\]]*\])+")


@dataclass(frozen=True)
class _AttrTest:
    name: str
    op: str | None
    value: str

    def matches(self, attrs: dict[str, str]) -> bool:
        if self.name not in attrs:
            return False
        actual = attrs[self.name]
        match self.op:
            case None:
                return True
            case "=":
                return actual == self.value
            case "*=":
                return self.value in actual
            case _:
                return actual.startswith(self.value)


@dataclass(frozen=True)
class _Compound:
    tag: str | None
    tests: tuple[_AttrTest, ...]
    classes: frozenset[str]

    def matches(self, node: Node) -> bool:
        if self.tag is not None and node.tag != self.tag:
            return False
        if self.classes and not self.classes <= set(node.attrs.get("class", "").split()):
            return False
        return all(test.matches(node.attrs) for test in self.tests)


def _compound(text: str) -> _Compound:
    prefix = _TAG_PREFIX.match(text)
    tag = prefix.group("tag") if prefix else None
    rest = text[prefix.end() if prefix else 0 :]
    tests: list[_AttrTest] = []
    classes: set[str] = set()
    position = 0
    for part in _COMPOUND_PART.finditer(rest):
        if part.start() != position:
            raise ValueError(f"unsupported selector: {text!r}")
        position = part.end()
        if part.group("id"):
            tests.append(_AttrTest("id", "=", part.group("id")))
        elif part.group("cls"):
            classes.add(part.group("cls"))
        else:
            value = next((v for v in part.group("dq", "sq", "bare") if v is not None), "")
            tests.append(_AttrTest(part.group("attr").lower(), part.group("op"), value))
    if position != len(rest):
        raise ValueError(f"unsupported selector: {text!r}")
    return _Compound(None if tag in (None, "*") else tag.lower(), tuple(tests), frozenset(classes))


def _parse_selector(selector: str) -> list[list[_Compound]]:
    groups = [g.strip() for g in selector.split(",")]
    return [[_compound(part) for part in _COMPOUND_SPLIT.findall(g)] for g in groups if g]


@dataclass(eq=False)
class Node:
    """An element; ``children`` holds elements and text strings in document order."""

    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)
    parent: Node | None = None

    def descendants(self) -> list[Node]:
        found: list[Node] = []
        for child in self.children:
            if isinstance(child, Node):
                found.append(child)
                found.extend(child.descendants())
        return found

    def select(self, selector: str) -> list[Node]:
        """Descendants matching any selector group, in document order."""
        groups = _parse_selector(selector)
        return [node for node in self.descendants() if any(self._matches(node, g) for g in groups)]

    def select_one(self, selector: str) -> Node | None:
        found = self.select(selector)
        return found[0] if found else None

    def _matches(self, node: Node, chain: list[_Compound]) -> bool:
        if not chain or not chain[-1].matches(node):
            return False
        remaining = chain[:-1]
        ancestor = node.parent
        while remaining and ancestor is not None and ancestor is not self:
            if remaining[-1].matches(ancestor):
                remaining = remaining[:-1]
            ancestor = ancestor.parent
        return not remaining

    def text(self, skip: str | None = None) -> str:
        """Visible text: <br> becomes a line break, other whitespace is collapsed per line."""
        skipped = set(map(id, self.select(skip))) if skip else set()
        pieces: list[str] = []
        self._collect(pieces, skipped)
        lines = (" ".join(line.split()) for line in "".join(pieces).split("\n"))
        return "\n".join(line for line in lines if line)

    def _collect(self, pieces: list[str], skipped: set[int]) -> None:
        for child in self.children:
            if isinstance(child, str):
                pieces.append(child.replace("\n", " "))
            elif child.tag == "br":
                pieces.append("\n")
            elif child.tag not in _RAW_TEXT and id(child) not in skipped:
                child._collect(pieces, skipped)


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self._stack: list[Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SELF_CLOSING_SIBLINGS and self._stack[-1].tag == tag:
            self._stack.pop()
        parent = self._stack[-1]
        node = Node(tag, {k: v or "" for k, v in attrs}, parent=parent)
        parent.children.append(node)
        if tag not in _VOID:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        parent = self._stack[-1]
        parent.children.append(Node(tag, {k: v or "" for k, v in attrs}, parent=parent))

    def handle_endtag(self, tag: str) -> None:
        for depth in range(len(self._stack) - 1, 0, -1):
            if self._stack[depth].tag == tag:
                del self._stack[depth:]
                return

    def handle_data(self, data: str) -> None:
        self._stack[-1].children.append(data)


def parse_html(markup: str) -> Node:
    """Parse a whole page (or fragment) into a tree; never raises on malformed markup."""
    builder = _TreeBuilder()
    builder.feed(markup)
    builder.close()
    return builder.root
