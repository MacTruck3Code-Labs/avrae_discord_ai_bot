"""Private reference lookup over one bounded synthetic release. Never a source of action parameters."""

import re
from typing import Literal

from ai_dm.database.models import Identifier, Record, Rules
from ai_dm.permissions import Denied
from ai_dm.rules import Catalog, Layer, RuleTitle


class Lookup(Record):
    mode: Literal["id", "title"]
    query: Identifier | RuleTitle


def lookup_request(text: str) -> Lookup | None:
    if not re.match(r"(?:look up rule|find rules)\b", text, re.I | re.ASCII):
        return None
    match = re.fullmatch(r"look up rule id ([A-Za-z0-9][A-Za-z0-9_:-]{0,127})[.?]?", text, re.I | re.ASCII)
    if match:
        return Lookup(mode="id", query=match[1])
    match = re.fullmatch(r"find rules about ([A-Za-z][A-Za-z0-9 ]{0,63})[.?]?", text, re.I | re.ASCII)
    if match:
        return Lookup(mode="title", query=match[1].lower())
    raise Denied()


class Reference(Record):
    rules: Rules
    definition_id: Identifier
    version: Identifier
    title: RuleTitle
    source_id: Identifier
    source_revision: Identifier
    page: int
    layer: Layer
    review: str | None


def references(catalog: Catalog, request: Lookup, *, review: bool) -> tuple[Reference, ...]:
    """Drop private and excluded candidates before matching. Never retry a missing ID as text."""
    results = []
    for row in catalog.definitions:
        allowed = catalog.available(row)
        if not allowed and not review:
            continue
        if request.mode == "id":
            if request.query != row.definition_id:
                continue
        elif not set(request.query.lower().split()) <= set(row.title.lower().split()):
            continue
        status = None
        if review:
            source = next(s for s in catalog.sources if s.source_id == row.source_id)
            status = "excluded" if source.excluded else row.visibility
            if row.audit:
                status += f", approved by host {row.audit.host}, decision {row.audit.decision_id}"
        results.append(
            Reference(
                rules=row.rules,
                definition_id=row.definition_id,
                version=row.version,
                title=row.title,
                source_id=row.source_id,
                source_revision=row.source_revision,
                page=row.page,
                layer=row.layer,
                review=status,
            )
        )
    return tuple(results)
