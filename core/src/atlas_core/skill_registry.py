"""The skills the model may call (skill_files/skills/*). The model writes one JSON object, {"skill": name, "args": {...}}; this module
accepts it only if the skill exists in the verified bundle, the arguments are exactly the ones the skill declares, and each argument
passes its type check. A call that fails any check is refused and nothing runs. Handlers are supplied by the Core; a skill without a
handler is refused as not wired, never guessed."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from . import skills

_TEXT_MAX = 300
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
INTEGER_MAX = 9999  # a citation index or a small count; no skill argument needs more
_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


class CallRefused(ValueError):
    """A model's skill call that cannot run. `code` names the first failed check; it never contains the model's text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Call:
    """A parsed skill call: the skill name and its arguments."""

    skill: str
    args: dict[str, Any]


def declared(doc: skills.Document) -> dict[str, str]:
    """The arguments a skill declares: {name: type}. A type is text, id, integer, month, or a|b for a closed list."""
    raw = doc.header.get("args", "")
    out: dict[str, str] = {}
    for item in filter(None, (x.strip() for x in raw.split(","))):
        name, sep, kind = item.partition(":")
        if not sep or not name.strip() or not kind.strip():
            raise skills.SkillError("bad_args_declaration", doc.path)
        out[name.strip()] = kind.strip()
    return out


def _check_text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _TEXT_MAX or _CONTROL.search(value):
        raise CallRefused("bad_argument")
    return value.strip()


def _check_id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise CallRefused("bad_argument")
    return value


def _check_integer(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= INTEGER_MAX:
        raise CallRefused("bad_argument")
    return value


def _check_month(value: Any) -> str:
    if not isinstance(value, str) or not _MONTH.fullmatch(value):
        raise CallRefused("bad_argument")
    return value


def _check(kind: str, value: Any) -> Any:
    if kind == "text":
        return _check_text(value)
    if kind == "id":
        return _check_id(value)
    if kind == "integer":
        return _check_integer(value)
    if kind == "month":
        return _check_month(value)
    if "|" in kind:
        if value not in kind.split("|"):
            raise CallRefused("bad_argument")
        return value
    raise CallRefused("unknown_type")


def parse(text: str, bundle: skills.Bundle) -> Call:
    """The one call in the model's text. Refused unless it is exactly one JSON object naming a known skill with exactly its arguments."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise CallRefused("no_call")
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        raise CallRefused("no_call") from None
    if not isinstance(data, dict) or set(data) != {"skill", "args"}:
        raise CallRefused("no_call")
    by_name = {doc.name: doc for doc in bundle.skills}
    name = data["skill"]
    if not isinstance(name, str) or name not in by_name:
        raise CallRefused("unknown_skill")
    spec = declared(by_name[name])
    args = data["args"]
    if not isinstance(args, dict) or set(args) != set(spec):
        raise CallRefused("bad_arguments")
    return Call(name, {key: _check(kind, args[key]) for key, kind in spec.items()})


def dispatch(call: Call, handlers: Mapping[str, Callable[[dict[str, Any]], Any]]) -> Any:
    """Run the handler registered for the call's skill with the call's arguments, and return its result."""
    handler = handlers.get(call.skill)
    if handler is None:
        raise CallRefused("not_wired")
    return handler(call.args)
