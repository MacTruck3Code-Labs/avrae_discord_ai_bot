"""Deterministic candidates from labelled sections. No executable effects or trusted source instructions."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import re
from typing import Literal
import unicodedata

from pydantic import Field, ValidationError, conint, constr

from ai_dm import pdf_intake
from ai_dm.database.models import Record
from ai_dm.ingestion import Declaration, Digest, MIB, _prose, inspect_source
from ai_dm.integrations.provider import document

VERSION = 1
MAX_RECORDS = 256
WarningCode = constr(strict=True, regex=r"^[a-z_]+\Z")
Alias = constr(strict=True, regex=r"^[a-z][a-z0-9_-]{0,47}\Z")


class Adventure(Record):
    kind: Literal["adventure"]
    chapters: conint(strict=True, ge=1, le=999) | None


class Spell(Record):
    kind: Literal["spell"]
    level: conint(strict=True, ge=0, le=9) | None
    range_ft: conint(strict=True, ge=0, le=100000) | None


class Item(Record):
    kind: Literal["item"]
    charges: conint(strict=True, ge=0, le=9999) | None


class Creature(Record):
    kind: Literal["creature"]
    hp: conint(strict=True, ge=1, le=99999) | None
    ac: conint(strict=True, ge=1, le=99) | None


class Rule(Record):
    kind: Literal["rule"]
    dc: conint(strict=True, ge=0, le=99) | None


class CharacterClass(Record):
    kind: Literal["class"]
    hit_die: Literal[6, 8, 10, 12] | None


class Species(Record):
    kind: Literal["species"]
    speed_ft: conint(strict=True, ge=0, le=999) | None


class Feat(Record):
    kind: Literal["feat"]
    min_level: conint(strict=True, ge=1, le=20) | None


class Table(Record):
    kind: Literal["table"]
    rows: conint(strict=True, ge=1, le=9999) | None


class Lore(Record):
    kind: Literal["lore"]


class Unknown(Record):
    kind: Literal["unknown"]


SCHEMAS = {
    "adventure": Adventure,
    "spell": Spell,
    "item": Item,
    "creature": Creature,
    "rule": Rule,
    "class": CharacterClass,
    "species": Species,
    "feat": Feat,
    "table": Table,
    "lore": Lore,
    "unknown": Unknown,
}
HEADER = re.compile(r"^(?:#{1,6}\s+)?(" + "|".join(SCHEMAS) + r")\s*:(.*)$", re.I | re.ASCII)


class Candidate(Record):
    candidate_id: Digest
    page: conint(strict=True, ge=1, le=999999) | None
    section: conint(strict=True, ge=1, le=MAX_RECORDS)
    line: conint(strict=True, ge=1, le=65536) | None
    name: constr(strict=True, min_length=1, max_length=100) | None
    alias: Alias | None
    facts: Adventure | Spell | Item | Creature | Rule | CharacterClass | Species | Feat | Table | Lore | Unknown = (
        Field(discriminator="kind")
    )
    requires: tuple[Alias, ...]
    dependencies: tuple[Digest, ...]
    warnings: tuple[WarningCode, ...]
    status: Literal["candidate", "incomplete", "conflict", "unsupported"]

    @property
    def name_key(self) -> str | None:
        if self.name:
            return " ".join(unicodedata.normalize("NFKC", self.name).casefold().split())
        return None

    def warn(self, *warnings: str):
        flags = set(self.warnings).union(warnings)
        if flags.intersection({"same_name", "duplicate_id", "edition_conflict", "ambiguous_dependency", "cycle"}):
            status = "conflict"
        elif flags.intersection({"unsupported_field", "unsupported_section"}):
            status = "unsupported"
        elif flags:
            status = "incomplete"
        else:
            status = "candidate"
        return self.copy(update=dict(warnings=tuple(sorted(flags)), status=status))


@dataclass(frozen=True)
class Section:
    page: int | None
    line: int | None
    kind: str
    name: str
    text: str
    pack: bool = False


def _sections(page: int, text: str):
    if len(text.encode()) > 65536:
        raise ValueError("Page too large")
    lines = text.splitlines()
    start = None
    kind, name = "unknown", ""
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        heading = HEADER.fullmatch(stripped)
        if heading or stripped.startswith("#"):
            if start is not None:
                yield Section(page, start + 1, kind, name, "\n".join(lines[start:i]))
            start = i
            kind, name = (heading[1].lower(), heading[2].strip()) if heading else ("unknown", "")
        elif start is None:
            start = i
    if start is not None:
        yield Section(page, start + 1, kind, name, "\n".join(lines[start:]))


def _read(raw: bytes, declaration: Declaration, digest: str, pages: tuple[int, ...]):
    kind = declaration.format
    if kind == "adventure":
        raise ValueError("Adventure graphs require private template review")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Changed original")
    if kind == "pdf":
        texts = pdf_intake.extract(raw)
        if tuple(range(1, len(texts) + 1)) != pages:
            raise ValueError("Changed page references")
        for number, text in zip(pages, texts):
            _prose(text)
            yield from _sections(number, text)
        return
    if len(raw) > MIB or inspect_source(raw, kind, digest).pages != pages:
        raise ValueError("Unsupported extraction size or references")
    if kind == "pack":
        for item in document(raw.decode(), MIB)["items"]:
            if len(item["desc"].encode()) > 65536:
                raise ValueError("Description too large")
            yield Section(None, None, "item", item["name"], item["desc"], True)
        return
    if kind == "json":
        texts = [row["text"] for row in document(raw.decode(), MIB)["pages"]]
    else:
        texts = raw.decode().split("\f")
    for number, text in zip(pages, texts):
        yield from _sections(number, text)


def candidate_id(identity: str, edition: str, ordinal: int) -> str:
    return hashlib.sha256(f"{VERSION}/{identity}/{edition}/{ordinal}".encode()).hexdigest()


def _candidate(part: Section, edition: str, identity: str, ordinal: int) -> Candidate:
    schema = SCHEMAS[part.kind]
    numeric = schema.__fields__.keys() - {"kind"}
    warnings = set()
    fields = {}
    name = part.name
    if not name or len(name) > 100 or not name.isprintable():
        warnings.add("invalid_name" if name else "missing_name")
        name = None
    if schema is Unknown:
        warnings.add("unsupported_section")
    elif not part.pack:
        for line in part.text.splitlines()[1:]:
            if not line.strip():
                continue
            key, sep, value = line.partition(":")
            key = key.strip().lower().replace("-", "_")
            if not sep or key not in numeric | {"id", "requires", "edition", "text"}:
                warnings.add("unsupported_field")
            elif key in fields:
                warnings.add("duplicate_" + key)
                fields[key] = None
            else:
                fields[key] = value.strip()
        if not fields.get("text"):
            warnings.add("missing_text")
    if "edition" in fields and fields["edition"] != edition:
        warnings.add("edition_conflict")
    alias = fields.get("id")
    if "id" in fields and not re.fullmatch(Alias.regex, alias or ""):
        warnings.add("invalid_id")
        alias = None
    requires = []
    if "requires" in fields:
        requires = [key.strip() for key in (fields["requires"] or "").split(",")]
        if (
            len(requires) > 16
            or len(set(requires)) != len(requires)
            or not all(re.fullmatch(Alias.regex, key) for key in requires)
        ):
            warnings.add("invalid_requires")
            requires = []
    values = {}
    for key in numeric:
        value = fields.get(key)
        if not value:
            warnings.add("missing_" + key)
        elif not re.fullmatch(r"[0-9]{1,6}", value):
            warnings.add("invalid_" + key)
        else:
            values[key] = int(value)
    try:
        facts = schema(kind=part.kind, **values)
    except ValidationError as error:
        for issue in error.errors():
            key = issue["loc"][0]
            warnings.add("invalid_" + key)
            values.pop(key, None)
        facts = schema(kind=part.kind, **values)
    return Candidate(
        candidate_id=candidate_id(identity, edition, ordinal),
        page=part.page,
        section=ordinal,
        line=part.line,
        name=name,
        alias=alias,
        facts=facts,
        requires=requires,
        dependencies=(),
        warnings=(),
        status="candidate",
    ).warn(*warnings)


def resolve(records: list[Candidate], external_names: set[str]) -> tuple[Candidate, ...]:
    """Resolve document-local IDs only. Recompute private cross-job conflicts at read time."""
    names = Counter(row.name_key for row in records if row.name_key)
    aliases = defaultdict(list)
    for i, row in enumerate(records):
        if row.alias:
            aliases[row.alias].append(i)
    links = [[] for _ in records]
    for i, row in enumerate(records):
        if row.name_key in external_names or names[row.name_key] > 1:
            row = row.warn("same_name")
        if row.alias and len(aliases[row.alias]) > 1:
            row = row.warn("duplicate_id")
        for alias in row.requires:
            targets = aliases[alias]
            if len(targets) == 1:
                links[i].append(targets[0])
            else:
                row = row.warn("ambiguous_dependency" if targets else "missing_dependency")
        records[i] = row.copy(update={"dependencies": tuple(records[j].candidate_id for j in links[i])})

    done = set()
    path = []

    def visit(i):
        if i in done:
            return
        if i in path:
            start = path.index(i)
            for j in path[start:]:
                records[j] = records[j].warn("cycle")
            return
        path.append(i)
        for j in links[i]:
            visit(j)
            if records[j].warnings:
                records[i] = records[i].warn("blocked_dependency")
        path.pop()
        done.add(i)

    for i in range(len(records)):
        visit(i)
    return tuple(records)


def normalize(raw: bytes, declaration: Declaration, digest: str, pages: tuple[int, ...], object_key: str):
    sections = []
    records = []
    for i, part in enumerate(_read(raw, declaration, digest, pages), 1):
        if i > MAX_RECORDS:
            raise ValueError("Too many sections")
        sections.append(part.text)
        records.append(_candidate(part, declaration.edition, object_key, i))
    if not records:
        raise ValueError("Empty extraction")
    return resolve(records, set()), tuple(sections)
