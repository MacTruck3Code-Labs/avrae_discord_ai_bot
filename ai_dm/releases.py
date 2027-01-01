"""Pure projection of revalidated host decisions. No grants, spawn, state migration or content I/O."""

from dataclasses import dataclass
import re
from typing import Literal

from ai_dm import content_review as content
from ai_dm.automation import Approved, Sentry
from ai_dm.database.models import Activation, Book, CampaignState, Rules, Scope
from ai_dm.database.review import Decision
from ai_dm.permissions import Denied
from ai_dm.rules import Catalog, CitedDefinition, EditionSource, Manifest


@dataclass(frozen=True)
class Request:
    operation: Literal["publish", "activate", "rollback"]
    selection: content.Request | None = None
    versions: tuple[tuple[str, tuple[int, ...]], ...] = ()
    revision: int | None = None


def parse(text: str) -> Request:
    if type(text) is not str or len(text) > 512 or not text.isascii():
        raise Denied()
    operation, origin, *fields = text.split()
    if origin != "synthetic":
        raise Denied()
    if operation == "publish":
        selection = content.parse("review synthetic " + " ".join(fields))
        if not selection.choices:
            raise Denied()
        return Request("publish", selection)
    if operation == "rollback" and len(fields) == 1 and re.fullmatch("0|[1-9][0-9]{0,18}", fields[0]):
        return Request("rollback", revision=int(fields[0]))
    if operation != "activate" or not 1 <= len(fields) <= 3:
        raise Denied()
    versions = {}
    for field in fields:
        match = re.fullmatch(r"([0-9a-f]{64})=(none|[1-9][0-9]{0,2}(?:,[1-9][0-9]{0,2}){0,4})", field)
        if not match or match[1] in versions:
            raise Denied()
        excluded = () if match[2] == "none" else tuple(sorted(map(int, match[2].split(","))))
        if len(set(excluded)) != len(excluded):
            raise Denied()
        versions[match[1]] = excluded
    return Request("activate", versions=tuple(sorted(versions.items())))


def pin(receipt: Decision, exclude: tuple[int, ...]) -> Book:
    data = receipt.payload
    if not isinstance(data, content.Selection):
        raise Denied()
    rows = data.proposal.records
    enabled = {row.candidate_id for row in rows if row.section not in exclude}
    if (
        not enabled
        or not set(exclude) <= {row.section for row in rows}
        or any(not enabled.issuperset(row.dependencies) for row in rows if row.candidate_id in enabled)
    ):
        raise Denied()
    package = data.package
    return Book(
        source=data.proposal.job.sha256,
        version=receipt.digest,
        package=(
            package.digest if package and any(r.candidate.candidate_id in enabled for r in package.recipes) else None
        ),
        exclude=exclude,
    )


@dataclass(frozen=True)
class Projection:
    manifest: Activation | Literal["empty"]
    catalog: Manifest
    automation: Approved | None

    def install(self, current: CampaignState) -> CampaignState:
        return CampaignState.parse_obj({
            **current.dict(),
            "revision": current.revision + 1,
            "settings": {**current.settings.dict(), "manifest": self.manifest},
            "rules": self.catalog.rules,
            "catalog_digest": self.catalog.digest if isinstance(self.catalog, Catalog) else None,
            "automation_digest": self.automation.active_digest if self.automation else None,
        })


def project(scope: Scope, host: int, edition: str, choices: tuple[tuple[Decision, tuple[int, ...]], ...]) -> Projection:
    """Bind the original package verbatim. Only the scoped gameplay view receives the manifest rules pin."""
    if not choices:
        rules = Rules(edition=edition, release_id=f"empty-{edition}-v1")
        return Projection("empty", Manifest(scope=scope, rules=rules, sources=(), definitions=()), None)
    active = Activation(scope=scope, host=host, edition=edition, books=tuple(pin(*c) for c in choices))
    rules = active.rules
    automation = None
    sources, definitions = [], []
    for book, (decision, excluded) in zip(active.books, choices, strict=True):
        data = decision.payload
        if (decision.scope, decision.owner_id, data.rules.edition) != (scope, host, edition):
            raise Denied()
        included = {r.candidate_id for r in data.proposal.records if r.section not in excluded}
        checks = decision.check_catalog(rules)
        if checks:
            rows = [d for d in checks.definitions if d.definition_id in included]
            if rows:
                sources.append(checks.sources[0].copy(update={"locators": tuple(d.locator for d in rows)}))
                definitions.extend(rows)
        if not book.package:
            continue
        automation = Approved(
            origin=active, package=data.package, approved_digest=decision.digest, active_digest=rules.release_id
        )
        sources.append(
            EditionSource(
                rules=rules,
                source_id=book.source,
                origin="synthetic",
                revision=book.package,
                compatible_with=edition,
                excluded=False,
                locators=tuple(r.candidate.candidate_id for r in automation.enabled),
            )
        )
        for recipe in automation.enabled:
            if not isinstance(recipe.effect, Sentry):
                definitions.append(
                    CitedDefinition(
                        **automation.definition(recipe).dict(),
                        page=recipe.candidate.page,
                        title=recipe.candidate.name,
                        visibility="player",
                        source_revision=book.package,
                        audit=None,
                    )
                )
    layers = [d.layer for d in definitions if d.layer != "specific"]
    if len(set(layers)) != len(layers):
        raise Denied()
    if not definitions:
        # Sentry-only snapshots have no lookup or PC action. Keep the automation pin for scene validation.
        catalog = Manifest(scope=scope, rules=rules, sources=(), definitions=())
    else:
        catalog = Catalog(scope=scope, host=host, rules=rules, sources=sources, definitions=definitions)
    return Projection(active, catalog, automation)
