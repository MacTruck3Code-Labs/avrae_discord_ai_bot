"""Bounded, inert source formats. No execution, normalization, rendering or reference resolution."""

from dataclasses import dataclass
import hashlib
import re
from typing import Literal

from pydantic import constr

from ai_dm import pdf_intake
from ai_dm.database.models import Identifier, Record
from ai_dm.integrations.provider import document

MIB = 1024 * 1024
LIMITS = {
    "pdf": 32 * MIB,
    "txt": 32 * MIB,
    "md": 32 * MIB,
    "json": MIB,
    "pack": MIB,
    "manual": 16384,
    "adventure": 65536,
}
MAX_PAGES = 2048


class Declaration(Record):
    edition: Literal["2014", "2024"]
    format: Literal["pdf", "txt", "md", "json", "pack", "manual", "adventure"]
    source_ref: Identifier
    rights: Literal["local-processing"]
    rights_ref: Identifier


Digest = constr(strict=True, regex=r"^[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class Inspection:
    sha256: str
    size: int
    pages: tuple[int, ...]


# Reject active markup, common interpreter/alias forms and disguised structured input.
# Prose remains untrusted even when it passes these checks.
_ACTIVE = re.compile(
    r"(?im)^[ \t]*(?:\#!|!|@echo\b|(?:from\s+\w+\s+)?import\s|(?:async\s+)?(?:def|function|class)\s"
    r"|(?:const|var|let|echo|exec|curl|wget|sudo|powershell|bash|python[0-9.]*)\s|(?:print|alert|eval|require)\s*\()"
    r"|<|\{\{|\}\}|\x60\x60\x60|javascript:|data:|%PDF-|PK\x03\x04"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f\ud800-\udfff]")


def _prose(value: str) -> None:
    if type(value) is not str or not value.strip() or value.lstrip().startswith(("{", "[")):
        raise ValueError("Expected prose")
    if _CONTROL.search(value) or _ACTIVE.search(value) or "\ufeff" in value:
        raise ValueError("Unsupported source")


def _bounded_json(text: str, depth_limit: int) -> dict:
    # Limit structural work before decoding, including arrays of tiny tokens and nesting bombs.
    if sum(text.count(c) for c in "{}[],:") > 20000 or sum(text.count(c) for c in "[{") > MAX_PAGES + 2:
        raise ValueError("Too many tokens")
    depth = digits = 0
    quoted = escaped = False
    for char in text:
        if not quoted and "0" <= char <= "9":
            digits += 1
            if digits > 6:
                raise ValueError("Oversized number")
        else:
            digits = 0
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted and char in "[{":
            depth += 1
            if depth > depth_limit:
                raise ValueError("Unsupported nesting")
        elif not quoted and char in "]}":
            depth -= 1
            if depth < 0:
                raise ValueError("Invalid nesting")
    return document(text, MIB)


def _structured(text: str, pack: bool) -> tuple[int, ...]:
    obj = _bounded_json(text, 3)
    if pack:
        if set(obj) != {"name", "items"} or type(obj["items"]) is not list or not 1 <= len(obj["items"]) <= 256:
            raise ValueError("Unsupported pack")
        _prose(obj["name"])
        for item in obj["items"]:
            if type(item) is not dict or set(item) != {"name", "desc"}:
                raise ValueError("Unsupported item")
            _prose(item["name"])
            _prose(item["desc"])
        return ()  # Pack items have no page numbers.
    if set(obj) != {"pages"} or type(obj["pages"]) is not list or not 1 <= len(obj["pages"]) <= MAX_PAGES:
        raise ValueError("Expected pages")
    numbers = []
    for page in obj["pages"]:
        if type(page) is not dict or set(page) != {"page", "text"}:
            raise ValueError("Unsupported page")
        number = page["page"]
        if type(number) is not int or not 1 <= number <= 999999 or (numbers and number <= numbers[-1]):
            raise ValueError("Invalid page order")
        _prose(page["text"])
        numbers.append(number)
    return tuple(numbers)


def adventure_graph(raw: bytes, edition: str):
    from ai_dm.adventure import Graph

    if type(raw) is not bytes or not 0 < len(raw) <= LIMITS["adventure"]:
        raise ValueError("Invalid adventure size")
    graph = Graph.parse_obj(_bounded_json(raw.decode("utf-8"), 6))
    if graph.edition != edition:
        raise ValueError("Adventure edition mismatch")
    return graph


def inspect_source(raw: bytes, kind: str, expected: str | None = None, *, edition: str | None = None) -> Inspection:
    if type(raw) is not bytes or not 0 < len(raw) <= LIMITS[kind]:
        raise ValueError("Invalid size")
    digest = hashlib.sha256(raw).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError("Checksum mismatch")
    if kind == "pdf":
        return Inspection(digest, len(raw), pdf_intake.pages(raw))
    if kind == "adventure":
        adventure_graph(raw, edition)
        return Inspection(digest, len(raw), ())
    text = raw.decode("utf-8")
    if kind in ("json", "pack"):
        pages = _structured(text, kind == "pack")
    else:
        count = text.count("\f") + 1
        if count > MAX_PAGES or (kind == "manual" and count != 1):
            raise ValueError("Invalid page count")
        for page in text.split("\f"):
            _prose(page)
        pages = tuple(range(1, count + 1))
    return Inspection(digest, len(raw), pages)
