"""Immutable publication and campaign switches. Files are verified outside the Mongo transaction."""

from dataclasses import dataclass
import re
import time
from typing import Literal
from weakref import WeakValueDictionary

from pydantic import StrictBool, conint, root_validator

from ai_dm import content_review, releases
from ai_dm.automation import Sentry
from ai_dm.database import interrupts, inventory
from ai_dm.database.models import Activation, CampaignState, DiscordId, Record, ReleaseDigest, Revision, Rules, Scope
from ai_dm.database.review import ContentService, Decision, _number
from ai_dm.database.schema import Conflict, content_fence, transaction
from ai_dm.database.store import _scene
from ai_dm.permissions import Actor, Denied, Grant
from ai_dm.rules import verify_catalog


class Audit(Record):
    scope: Scope
    owner_id: DiscordId
    interactions: tuple[DiscordId, DiscordId]
    at_ms: conint(strict=True, gt=0, lt=2**63)
    campaign_revision: Revision


class Publication(Audit):
    version: ReleaseDigest
    approval: Decision

    @root_validator(skip_on_failure=True)
    def bound(cls, values):
        decision = values["approval"]
        if (
            decision.operation != "approved"
            or (decision.scope, decision.owner_id, decision.digest)
            != (values["scope"], values["owner_id"], values["version"])
            or decision.campaign_revision > values["campaign_revision"]
        ):
            raise ValueError("Invalid publication")
        return values

    @property
    def selection(self):
        return content_review.Request(job_id=self.approval.job_id, choices=self.approval.payload.proposal.choices)


class Migration(Record):
    """Only retention is authorized. No instance balances or character details in the operator audit."""

    decision: Literal["retain"]
    incompatible_gear: StrictBool
    incompatible_sheets: StrictBool


def _conduit_keys(version, recipes, excluded=()) -> set[tuple[str, str]]:
    return {
        (version, recipe.candidate.candidate_id)
        for recipe in recipes
        if recipe.effect.kind == "conduit" and recipe.candidate.section not in excluded
    }


async def _original_conduits(db, campaign, rules, session) -> set[tuple[str, str]]:
    """Identify imports by the exact package and enabled definition at the instance's original pin."""
    origin = (
        campaign.settings.manifest if rules == campaign.rules else await inventory._origin(db, campaign, rules, session)
    )
    if origin == "empty" or not origin.automation:
        return set()
    book = origin.automation
    publication = await published_version(db, campaign, origin.host, book.version, session)
    if not publication or releases.pin(publication.approval, book.exclude) != book:
        raise Denied()
    return _conduit_keys(book.package, publication.approval.payload.package.recipes, book.exclude)


async def _incompatible_gear(db, campaign, active, session) -> bool:
    """Compare imported definitions only. The host needs no owner, equipment or balance details."""
    enabled = _conduit_keys(active.package.digest, active.enabled) if active else set()
    origins = {}
    fields = {"_id": 0, "rules": 1, "version": 1, "definition_id": 1}
    async for row in db.dm_inventory.find({**campaign.scope.query(), "kind": "gear"}, fields, session=session):
        key = row["version"], row["definition_id"]
        if key in enabled:
            continue
        rules = Rules.parse_obj(row["rules"])
        if rules not in origins:
            origins[rules] = await _original_conduits(db, campaign, rules, session)
        if key in origins[rules]:
            return True
    return False


async def _migration(db, campaign, projection, session):
    rules = projection.catalog.rules
    query = campaign.scope.query()
    sheets = [
        {f"{field}.beyond": {"$ne": None}, f"{field}.beyond.rules": {"$ne": rules.dict()}}
        for field in ("staged", "sheet")
    ]
    return Migration(
        decision="retain",
        incompatible_gear=await _incompatible_gear(db, campaign, projection.automation, session),
        incompatible_sheets=bool(
            await db.dm_character_state.find_one({**query, "$or": sheets}, {"_id": 1}, session=session)
        ),
    )


class Change(Audit):
    operation: Literal["activate", "rollback"]
    target_revision: Revision | None
    before: Activation | Literal["empty"]
    after: Activation | Literal["empty"]
    release_id: ReleaseDigest | Literal["empty"]
    migration: Migration

    @root_validator(skip_on_failure=True)
    def bound(cls, v):
        for pin in (v["before"], v["after"]):
            if pin != "empty" and (pin.scope, pin.host) != (v["scope"], v["owner_id"]):
                raise ValueError("Invalid activation scope")
        expected = "empty" if v["after"] == "empty" else v["after"].rules.release_id
        if expected != v["release_id"] or (v["operation"] == "rollback") != (v["target_revision"] is not None):
            raise ValueError("Invalid activation receipt")
        return v


@dataclass(frozen=True)
class Plan:
    campaign: CampaignState
    decisions: tuple[Decision, ...]
    projection: releases.Projection | None
    unchanged: bool
    migration: Migration | None = None


@dataclass(frozen=True)
class Review:
    grant: Grant
    interaction: int
    deadline: float
    request: releases.Request
    plan: Plan


@dataclass(frozen=True)
class Protection:
    version: str
    active: bool
    manifests: int
    instances: int
    history: int
    deletion_allowed: Literal[False] = False
    migration: Literal["retain"] = "retain"


@dataclass(frozen=True)
class Status:
    campaign: CampaignState
    recent: tuple[Publication, ...]
    changes: tuple[Change, ...]


def _key(campaign, grant):
    return {**campaign.scope.query(), "owner_id": grant.actor.user_id}


async def published_version(db, campaign, owner_id, version, session) -> Publication | None:
    """Internal snapshot lookup by exact scoped owner and version, including historical gear provenance."""
    row = await db.dm_content_releases.find_one(
        {**campaign.scope.query(), "owner_id": owner_id, "version": version}, {"_id": 0}, session=session
    )
    if not row:
        return None
    release = Publication.parse_obj(row)
    if (
        release.scope != campaign.scope
        or release.owner_id != owner_id
        or release.version != version
        or release.approval.payload.rules.edition != campaign.rules.edition
    ):
        raise Denied()
    return release


async def installed(db, campaign, grant, session):
    """Reconstitute the exact active projection from immutable publications. No latest lookup."""
    active = campaign.settings.manifest
    if active == "empty" or active.host != grant.actor.user_id:
        raise Denied()
    choices = []
    for book in active.books:
        publication = await published_version(db, campaign, grant.actor.user_id, book.version, session)
        if not publication:
            raise Denied()
        choices.append((publication.approval, book.exclude))
    current = releases.project(campaign.scope, active.host, active.edition, tuple(choices))
    if current.manifest != active:
        raise Denied()
    verify_catalog(campaign, current.catalog)
    return current


def _sentries(automation):
    return tuple(r for r in automation.enabled if isinstance(r.effect, Sentry)) if automation else ()


async def _scenes(db, campaign, projection, session, *, write=False):
    """Change only the catalog, package and turn pin. Never replace an encounter with an old snapshot."""
    query = {f"facts.manifest.{k}": v for k, v in campaign.scope.query().items()}
    updated = projection.install(campaign) if projection else None
    for fighting, collection in ((True, db.dm_combat_state), (False, db.dm_scenes)):
        async for row in collection.find(query, session=session):
            key = row.pop("_id")
            scene = _scene(row, fighting)
            verify_catalog(campaign, scene.facts.manifest)
            if fighting:
                interrupts.validate_release(campaign, scene)
                if scene.blocked() or (scene.turns and getattr(scene.turns.reactions, "held", ())):
                    raise Denied()
            if not projection:
                continue
            changes = {"facts.manifest": projection.catalog.dict()}
            if fighting:
                if _sentries(scene.automation) != _sentries(projection.automation):
                    raise Denied()  # No implicit migration of a living or defeated NPC.
                changes["automation"] = projection.automation.dict() if projection.automation else None
                if scene.turns:
                    changes["turns.rules"] = updated.rules.dict()
                for i in range(len(scene.others)):
                    changes[f"others.{i}.facts.manifest"] = changes["facts.manifest"]
            for path, value in changes.items():
                *parts, leaf = path.split(".")
                dest = row
                for part in parts:
                    dest = dest[int(part)] if isinstance(dest, list) else dest[part]
                dest[leaf] = value
            proposed = _scene(row, fighting)
            if fighting:
                interrupts.validate_release(updated, proposed)
            else:
                verify_catalog(updated, proposed.facts.manifest)
            if write:
                result = await collection.update_one({"_id": key, **query}, {"$set": changes}, session=session)
                if result.matched_count != 1:
                    raise Conflict()


class ReleaseService:
    def __init__(self, content: ContentService):
        self.content = content
        self.db = content.db
        self._prepared = WeakValueDictionary()
        self._live = WeakValueDictionary()

    async def _campaign(self, grant, session):
        campaign, status = await self.content.setup._current(grant.actor, grant, session)
        if not status.settings or status.pending:
            raise Denied()
        active = status.settings.manifest
        if active != "empty" and active.host != grant.actor.user_id:
            raise Denied()
        return campaign

    async def status(self, actor: Actor, grant: Grant) -> Status:
        await self.content._authorize(actor, grant)
        async with transaction(self.db) as session:
            campaign = await self._campaign(grant, session)
            query = _key(campaign, grant)
            records = []
            for collection, model in ((self.db.dm_content_releases, Publication), (self.db.dm_content_changes, Change)):
                cursor = collection.find(query, {"_id": 0}, session=session).sort([("at_ms", -1), ("_id", -1)])
                records.append(tuple(model.parse_obj(row) for row in await cursor.to_list(5)))
            return Status(campaign, *records)

    async def protection(self, actor: Actor, grant: Grant, version: str) -> Protection:
        """Read-only. A published approval always retains its extraction, index and protected original."""
        if type(version) is not str or not re.fullmatch("[0-9a-f]{64}", version):
            raise Denied()
        await self.content._authorize(actor, grant)
        async with transaction(self.db) as session:
            campaign = await self._campaign(grant, session)
            release = await published_version(self.db, campaign, grant.actor.user_id, version, session)
            if not release:
                raise Denied()
            query = campaign.scope.query()
            active = campaign.settings.manifest
            enabled = active != "empty" and any(b.version == version for b in active.books)
            manifests = await self.db.dm_content_changes.count_documents(
                {**query, "after.books.version": version}, session=session
            )
            package = release.approval.payload.package
            instances = 0
            if package:
                instances = await self.db.dm_inventory.count_documents(
                    {**query, "version": package.digest}, session=session
                )
            history = await self.db.dm_action_journal.count_documents(
                {**query, "automation.approved_digest": version}, session=session
            )
            return Protection(version, enabled, manifests, instances, history)

    async def _targets(self, campaign, grant, req, session):
        if req.selection:
            return ()
        versions = req.versions
        if req.operation == "rollback":
            query = _key(campaign, grant)
            if req.revision == 0:
                query["before"] = "empty"
            else:
                query["campaign_revision"] = req.revision
            row = await self.db.dm_content_changes.find_one(query, {"_id": 0}, session=session)
            if not row:
                raise Denied()
            audit = Change.parse_obj(row)
            prior = audit.after if req.revision else audit.before
            if prior == "empty":
                return ()
            versions = tuple((book.version, book.exclude) for book in prior.books)
        targets = []
        for version, exclude in versions:
            release = await published_version(self.db, campaign, grant.actor.user_id, version, session)
            if not release:
                raise Denied()
            targets.append((release, exclude))
        if req.operation == "rollback" and tuple(releases.pin(p.approval, e) for p, e in targets) != prior.books:
            raise Denied()
        return tuple(targets)

    async def _plan(self, grant, req, originals, session):
        campaign = await self._campaign(grant, session)
        targets = await self._targets(campaign, grant, req, session)
        selections = (req.selection,) if req.selection else tuple(p.selection for p, _ in targets)
        decisions = []
        for selection, original in zip(selections, originals, strict=True):
            current = await self.content._snapshot(grant, selection, original, session)
            if not current.receipt:
                raise Denied()
            decisions.append(current.receipt)
        if req.selection:
            (decision,) = decisions
            previous = await published_version(self.db, campaign, grant.actor.user_id, decision.digest, session)
            if previous and previous.approval != decision:
                raise Denied()
            plan = Plan(campaign, tuple(decisions), None, previous is not None)
        else:
            if tuple(decisions) != tuple(p.approval for p, _ in targets):
                raise Denied()
            projection = releases.project(
                campaign.scope,
                grant.actor.user_id,
                campaign.rules.edition,
                tuple((p.approval, excluded) for p, excluded in targets),
            )
            plan = Plan(
                campaign,
                tuple(decisions),
                projection,
                projection.manifest == campaign.settings.manifest,
                await _migration(self.db, campaign, projection, session),
            )
        await _scenes(self.db, campaign, plan.projection, session)
        return plan

    async def _read(self, actor, grant, req, *, review=None, number=None):
        await self.content._authorize(actor, grant)
        async with self.content.library.slots:
            async with transaction(self.db) as session:
                campaign = await self._campaign(grant, session)
                targets = await self._targets(campaign, grant, req, session)
            selections = (req.selection,) if req.selection else tuple(p.selection for p, _ in targets)
            originals = [await self.content._original(actor, grant, s) for s in selections]
            async with transaction(self.db) as session:
                plan = await self._plan(grant, req, originals, session)
                if review is None:
                    return plan
                self._check(grant, number, review)
                if plan != review.plan or plan.unchanged:
                    raise Denied()
                receipt = await self._commit(plan, review, number, session)
                await self.content._authorize(actor, grant)
                self._check(grant, number, review)
                return receipt

    async def _commit(self, plan, review, number, session):
        campaign, grant = plan.campaign, review.grant
        scope = campaign.scope
        await content_fence(self.db, scope, session)
        ids = (review.interaction, number)
        for collection in (self.db.dm_content_decisions, self.db.dm_content_changes, self.db.dm_content_releases):
            if await collection.find_one({**scope.query(), "interactions": {"$in": ids}}, {"_id": 1}, session=session):
                raise Denied()
        audit = dict(scope=scope, owner_id=grant.actor.user_id, interactions=ids, at_ms=time.time_ns() // 1000000)
        if not plan.projection:
            (decision,) = plan.decisions
            publication = Publication(
                **audit, campaign_revision=grant.revision, version=decision.digest, approval=decision
            )
            await self.db.dm_content_releases.insert_one(publication.dict(), session=session)
            return publication
        updated = plan.projection.install(campaign)
        result = await self.db.dm_campaigns.replace_one(
            {**scope.query(), "revision": grant.revision, "pending": None, "rules": campaign.rules.dict()},
            updated.dict(),
            session=session,
        )
        if result.modified_count != 1:
            raise Conflict()
        await _scenes(self.db, campaign, plan.projection, session, write=True)
        change = Change(
            **audit,
            campaign_revision=updated.revision,
            operation=review.request.operation,
            before=campaign.settings.manifest,
            after=updated.settings.manifest,
            target_revision=review.request.revision,
            migration=plan.migration,
            release_id="empty" if updated.settings.manifest == "empty" else updated.rules.release_id,
        )
        await self.db.dm_content_changes.insert_one(change.dict(), session=session)
        return change

    async def prepare(self, actor: Actor, grant: Grant, interaction: int, instruction: str) -> Review:
        _number(interaction)
        req = releases.parse(instruction)
        plan = await self._read(actor, grant, req)
        if interaction in self._prepared or interaction in self._live:
            raise Denied()
        review = Review(grant, interaction, time.monotonic() + 120, req, plan)
        self._prepared[interaction] = review
        return review

    async def verify_display(self, actor, grant, review):
        if (
            review.grant != grant
            or self._prepared.get(review.interaction) is not review
            or review.plan != await self._read(actor, grant, review.request)
            or time.monotonic() >= review.deadline
        ):
            raise Denied()

    def delivered(self, review):
        if (
            self._prepared.get(review.interaction) is not review
            or review.plan.unchanged
            or time.monotonic() >= review.deadline
        ):
            raise Denied()
        del self._prepared[review.interaction]
        self._live[review.interaction] = review

    def _check(self, grant, number, review):
        _number(number)
        if (
            type(review) is not Review
            or self._live.get(review.interaction) is not review
            or review.grant != grant
            or number == review.interaction
            or time.monotonic() >= review.deadline
        ):
            raise Denied()

    async def finish(self, actor: Actor, grant: Grant, number: int, review: Review, *, confirm: bool):
        await self.content._authorize(actor, grant)
        self._check(grant, number, review)
        if type(confirm) is not bool:
            raise Denied()
        if not confirm:
            del self._live[review.interaction]
            return None
        result = await self._read(actor, grant, review.request, review=review, number=number)
        self._live.pop(review.interaction, None)
        return result

    async def verify_receipt(self, actor, grant, receipt):
        await self.content._authorize(actor, grant)
        async with transaction(self.db) as session:
            campaign = await self._campaign(grant, session)
            collection = self.db.dm_content_changes if isinstance(receipt, Change) else self.db.dm_content_releases
            row = await collection.find_one(
                {**_key(campaign, grant), "interactions": receipt.interactions[1]}, {"_id": 0}, session=session
            )
            if not row or type(receipt).parse_obj(row) != receipt or receipt.campaign_revision != campaign.revision:
                raise Denied()
