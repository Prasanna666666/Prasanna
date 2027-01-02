"""Query language for the local photos and document search.

Syntax (all words are case-insensitive):
  boiler service        both words must appear (any order)
  "boiler service"      the exact phrase must appear as written
  boiler -gas           exclude a word or phrase
  boiler OR gas         either side (OR must be upper case)
  (boiler OR gas) -oil  grouping with parentheses
  serv*                 any word starting with "serv"

A bare word must match a whole word (not part of another word). Words are split at any punctuation,
so "beach_holiday.jpg" contains "beach" and "holiday". Malformed queries raise QueryError with a reason;
they are never silently treated as matching nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_QUERY_CHARS = 300
_TOKEN = re.compile(r'\s*(?:(\()|(\))|"([^"]*)"|(-?)([^\s()"]+))')
_WORD = re.compile(r"[^\W_]+")


class QueryError(ValueError):
    """The query text cannot be understood. The message says what to fix."""


@dataclass(frozen=True)
class Term:
    """A search term: its casefolded text, and whether it is a phrase or a prefix."""

    text: str  # casefolded
    phrase: bool = False
    prefix: bool = False


@dataclass(frozen=True)
class Not:
    """A negated search expression."""

    operand: object


@dataclass(frozen=True)
class And:
    """A search expression that needs all of its items."""

    items: tuple


@dataclass(frozen=True)
class Or:
    """A search expression that needs any of its items."""

    items: tuple


def _tokens(query: str) -> list[tuple[str, str]]:
    if len(query) > MAX_QUERY_CHARS:
        raise QueryError(f"The search is longer than {MAX_QUERY_CHARS} characters. Shorten it.")
    out: list[tuple[str, str]] = []
    pos = 0
    while pos < len(query):
        if query[pos].isspace():
            pos += 1
            continue
        if query[pos] == '"':
            end = query.find('"', pos + 1)
            if end < 0:
                raise QueryError('A quotation mark is not closed. Add the closing " after the phrase.')
            phrase = " ".join(_WORD.findall(query[pos + 1 : end].casefold()))
            if not phrase:
                raise QueryError("A quoted phrase is empty. Put words between the quotation marks, or remove them.")
            out.append(("phrase", phrase))
            pos = end + 1
            continue
        if query[pos] in "()":
            out.append((query[pos], query[pos]))
            pos += 1
            continue
        end = pos
        while end < len(query) and not query[end].isspace() and query[end] not in '()"':
            end += 1
        raw = query[pos:end]
        pos = end
        if raw == "-":
            out.append(("neg", "-"))
        elif raw.startswith("-"):
            out.append(("neg", raw[1:]))
            out.append(("word", raw[1:]))
        else:
            out.append(("word", raw))
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.at = 0

    def peek(self) -> str | None:
        """Return the kind of the next token, or None at the end."""
        return self.tokens[self.at][0] if self.at < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        """Consume and return the next token."""
        token = self.tokens[self.at]
        self.at += 1
        return token

    def parse(self):
        """Parse the tokens into a search expression, raising an error when the search is empty."""
        if not self.tokens:
            raise QueryError("The search is empty.")
        node = self.or_expr()
        if self.peek() == ")":
            raise QueryError('A closing parenthesis has no opening one. Remove it or add "(" before its group.')
        if self.at < len(self.tokens):
            raise QueryError("The search could not be read. Check the words, quotation marks and parentheses.")
        return node

    def or_expr(self):
        """Parse terms joined by OR."""
        items = [self.and_expr()]
        while self.peek() == "word" and self.tokens[self.at][1] == "OR":
            self.take()
            if self.peek() in (None, ")"):
                raise QueryError('"OR" needs something after it, for example "boiler OR gas".')
            items.append(self.and_expr())
        return items[0] if len(items) == 1 else Or(tuple(items))

    def and_expr(self):
        """Parse terms joined by AND, or by simply being next to each other."""
        items = []
        while self.peek() not in (None, ")") and not (self.peek() == "word" and self.tokens[self.at][1] == "OR"):
            items.append(self.unary())
        if not items:
            raise QueryError('"OR" needs something before it, for example "boiler OR gas".')
        return items[0] if len(items) == 1 else And(tuple(items))

    def unary(self):
        """Parse an optional negation followed by an atom."""
        kind = self.peek()
        if kind == "neg":
            self.take()
            if self.peek() in (None, ")") or (self.peek() == "word" and self.tokens[self.at][1] == "OR"):
                raise QueryError('A "-" must be followed by a word or phrase to exclude, for example "boiler -gas".')
            return Not(self.atom())
        return self.atom()

    def atom(self):
        """Parse a bracketed group or a single word."""
        kind = self.peek()
        if kind == "(":
            self.take()
            if self.peek() in (None, ")"):
                raise QueryError("A parenthesis group is empty. Put words inside it.")
            node = self.or_expr()
            if self.peek() != ")":
                raise QueryError('An opening parenthesis is not closed. Add ")" after its group.')
            self.take()
            return node
        if kind == "phrase":
            _, value = self.take()
            return Term(value, phrase=True)
        if kind == "word":
            _, value = self.take()
            if value == "OR":
                raise QueryError('"OR" must have a word on each side, for example "boiler OR gas".')
            prefix = value.endswith("*")
            folded = value.rstrip("*").casefold()
            if not _WORD.findall(folded):
                raise QueryError(f'"{value}" has no letters or digits to search for.')
            words = _WORD.findall(folded)
            if len(words) > 1:
                return And(tuple(Term(w) for w in words))
            return Term(words[0], prefix=prefix)
        raise QueryError("The search could not be read. Check the words, quotation marks and parentheses.")


def parse(query: str):
    """Return the parsed query tree. Raises QueryError for an empty or malformed query."""
    return _Parser(_tokens(query)).parse()


def _term_matches(term: Term, folded: str, tokens: set[str]) -> bool:
    if term.phrase:  # whole words only: "at dog" is not found inside "cat dog"
        return f" {term.text} " in f" {' '.join(_WORD.findall(folded))} "
    if term.prefix:
        return any(token.startswith(term.text) for token in tokens)
    return term.text in tokens


def _evaluate(node, folded: str, tokens: set[str]) -> bool:
    if isinstance(node, Term):
        return _term_matches(node, folded, tokens)
    if isinstance(node, Not):
        return not _evaluate(node.operand, folded, tokens)
    if isinstance(node, And):
        return all(_evaluate(item, folded, tokens) for item in node.items)
    return any(_evaluate(item, folded, tokens) for item in node.items)


def compile_query(query: str):
    """Parse once and return a function that tests one line of text. Raises QueryError if malformed."""
    if not query.strip():
        return lambda text: True
    tree = parse(query)

    def test(text: str) -> bool:
        folded = text.casefold()
        return _evaluate(tree, folded, set(_WORD.findall(folded)))

    return test


def matches(query: str, text: str) -> bool:
    """True when `text` satisfies the query. An empty query matches everything. Raises QueryError if malformed."""
    return compile_query(query)(text)
