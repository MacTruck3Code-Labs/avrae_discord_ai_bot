"""Host-only adventure approval and reversible campaign selection. No gameplay writes or name lookup."""

import asyncio
from dataclasses import dataclass
import re
import time
from typing import Literal

from pydantic import Field, root_validator

from ai_dm import source_volume
from ai_dm.adventure import Graph, Report
from ai_dm.automation import JobId
from ai_dm.content_review import digest
from ai_dm.database.library import Job, Library
from ai_dm.database.confirmation import ConfirmationService
from ai_dm.database.models import AdventureStart, CampaignState, Record, ReleaseDigest
from ai_dm.database.releases import Audit, _scenes
from ai_dm.database.review import ContentService
from ai_dm.database.schema import Conflict, content_fence, transaction
from ai_dm.database.worlds import saved
from ai_dm.ingestion import LIMITS, adventure_graph
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole


class Template(Record):
    job_id: JobId
    job: Job
    graph: Graph


class Approval(Audit):
    version: ReleaseDigest
    template: Template

    @root_validator(skip_on_failure=True)
    def bound(cls, values):
        template = values["template"]
        job = template.job
        if (
            (job.scope, job.owner_id) != (values["scope"], values["owner_id"])
            or job.declaration.format != "adventure"
            or job.declaration.edition != template.graph.edition
            or job.pages
            or len(set(values["interactions"])) != 2
            or digest(template) != values["version"]
            or template.graph.review().problems
        ):
            raise ValueError("Invalid adventure approval")
        return values


class Change(Audit):
    before: AdventureStart | None = Field(...)
    after: AdventureStart | None = Field(...)

    @root_validator(skip_on_failure=True)
    def scoped(cls, values):
        for pin in (values["before"], values["after"]):
            if pin and (pin.scope, pin.owner_id) != (values["scope"], values["owner_id"]):
                raise ValueError("Invalid adventure switch")
        return values


@dataclass(frozen=True)
class Request:
    operation: Literal["review", "activate", "clear"]
    key: str
    chapter: str = ""
    party: tuple[int, ...] = ()
    page: int = 1


def parse(text: str) -> Request:
    if type(text) is not str or len(text) > 512 or not text.isascii():
        raise Denied()
    match = re.fullmatch(r"review adventure ([a-f0-9]{32})(?: page ([1-9][0-9]?))?", text)
    if match:
        return Request("review", match[1], page=int(match[2] or 1))
    match = re.fullmatch(r"clear adventure ([a-f0-9]{64})", text)
    if match:
        return Request("clear", match[1])
    match = re.fullmatch(
        r"activate adventure ([a-f0-9]{64}) ([a-z][a-z0-9-]{0,23}) ([1-9][0-9]{0,18}(?:,[1-9][0-9]{0,18}){0,11})",
        text,
    )
    if not match:
        raise Denied()
    return Request("activate", match[1], match[2], tuple(map(int, match[3].split(","))))


@dataclass(frozen=True)
class Plan:
    campaign: CampaignState
    template: Template | None
    approval: Approval | None
    report: Report | None
    selection: AdventureStart | None

    def actionable(self, request: Request) -> bool:
        if request.operation == "review":
            return not self.report.problems and self.approval is None and request.page == 1
        return self.selection != self.campaign.adventure


@dataclass(frozen=True)
class Review:
    grant: Grant
    interaction: int
    deadline: float
    request: Request
    plan: Plan

    @property
    def actionable(self):
        return self.plan.actionable(self.request)


def _select(request, campaign, approval):
    graph = approval.template.graph
    chapter = next((c for c in graph.chapters if c.id == request.chapter), None)
    if not chapter or not set(request.party) <= set(campaign.settings.party):
        raise Denied()
    room = next(room for room in graph.locations if room.id == chapter.start)
    if len(request.party) > len(room.spawns):
        raise Denied()
    return AdventureStart(
        scope=campaign.scope,
        edition=graph.edition,
        owner_id=approval.owner_id,
        version=approval.version,
        chapter=chapter.id,
        location=room.id,
        party=request.party,
    )


async def approved_template(db, campaign: CampaignState, actor: Actor, session, *, activated_at=None) -> Template:
    """Resolve only the selected party's immutable approval. Never expose this record to a player."""
    start = campaign.adventure
    if (
        not start
        or actor.user_id not in start.party
        or (actor.guild_id, actor.channel_id) != (campaign.scope.guild_id, campaign.scope.channel_id)
        or campaign.role(start.owner_id) != OperatorRole.HOST
    ):
        raise Denied()
    key = {**campaign.scope.query(), "owner_id": start.owner_id}
    row = await db.dm_adventure_templates.find_one({**key, "version": start.version}, {"_id": 0}, session=session)
    if not row:
        raise Denied()
    approval = Approval.parse_obj(row)
    template = approval.template
    request = Request("activate", start.version, start.chapter, start.party)
    if (
        approval.scope != campaign.scope
        or approval.campaign_revision >= campaign.revision
        or (activated_at is not None and approval.campaign_revision >= activated_at)
        or template.job.revision > approval.campaign_revision
        or template.job.size > LIMITS["adventure"]
        or _select(request, campaign, approval) != start
    ):
        raise Denied()
    job = await db.dm_sourcebooks.find_one({**key, "_id": template.job_id}, {"_id": 0}, session=session)
    if not job or Library._check(job, campaign.scope, start.owner_id) != template.job:
        raise Denied()
    return template


def verified_graph(template: Template) -> Graph:
    """Check the original outside transactions, including the hash and exact normalized graph."""
    job = template.job
    raw = source_volume.read(source_volume.ROOT, job.scope, job.owner_id, job.sha256, job.size)
    graph = adventure_graph(raw, job.declaration.edition)
    if graph != template.graph:
        raise Denied()
    return graph


class AdventureService(ConfirmationService[Review]):
    def __init__(self, content: ContentService):
        super().__init__(content, parse, Review)
        self.library = content.library

    async def _campaign(self, grant, session):
        campaign, status = await self.content.setup._current(grant.actor, grant, session)
        if not status.settings or status.pending:
            raise Denied()
        if campaign.adventure and campaign.adventure.owner_id != grant.actor.user_id:
            raise Denied()
        return campaign

    async def status(self, actor: Actor, grant: Grant) -> AdventureStart | None:
        await self.content._authorize(actor, grant)
        async with transaction(self.db) as session:
            campaign = await self._campaign(grant, session)
            return campaign.adventure

    async def _source(self, grant, request, session):
        campaign = await self._campaign(grant, session)
        if request.operation == "clear":
            if not campaign.adventure or campaign.adventure.version != request.key:
                raise Denied()
            return campaign, None, None, None
        scope, owner = campaign.scope, grant.actor.user_id
        key = {**scope.query(), "owner_id": owner}
        field = "template.job_id" if request.operation == "review" else "version"
        row = await self.db.dm_adventure_templates.find_one({**key, field: request.key}, {"_id": 0}, session=session)
        approval = Approval.parse_obj(row) if row else None
        if request.operation == "activate":
            if not approval or approval.version != request.key:
                raise Denied()
            job_id = approval.template.job_id
        else:
            job_id = request.key
        row = await self.library.jobs.find_one({**key, "_id": job_id}, {"_id": 0}, session=session)
        if not row:
            raise Denied()
        job = self.library._check(row, scope, owner)
        if (
            job.declaration.format != "adventure"
            or job.pages
            or job.declaration.edition != campaign.rules.edition
            or job.size > LIMITS["adventure"]
        ):
            raise Denied()
        return campaign, approval, job_id, job

    async def _read(self, actor, grant, request, *, review=None, number=None):
        await self.content._authorize(actor, grant)
        async with self.library.slots:
            async with transaction(self.db) as session:
                source = await self._source(grant, request, session)
            campaign, approval, job_id, job = source
            template = report = selection = None
            if job:
                raw = await asyncio.to_thread(
                    source_volume.read, self.library.root, job.scope, job.owner_id, job.sha256, job.size
                )
                graph = await asyncio.to_thread(adventure_graph, raw, job.declaration.edition)
                template = Template(job_id=job_id, job=job, graph=graph)
                report = graph.review()
                if approval and (approval.template != template or approval.campaign_revision > campaign.revision):
                    raise Denied()
                if request.operation == "activate":
                    selection = _select(request, campaign, approval)
            plan = Plan(campaign, template, approval, report, selection)
            async with transaction(self.db) as session:
                if source != await self._source(grant, request, session):
                    raise Denied()
                await _scenes(self.db, campaign, None, session)
                if selection:
                    await saved(self.db, selection, campaign.revision, session)
                if review is None:
                    return plan
                self._check(grant, number, review)
                if plan != review.plan or not plan.actionable(request):
                    raise Denied()
                receipt = await self._commit(plan, review, number, session)
                await self.content._authorize(actor, grant)
                self._check(grant, number, review)
                return receipt

    async def _commit(self, plan, review, number, session):
        campaign = plan.campaign
        scope = campaign.scope
        await content_fence(self.db, scope, session)
        ids = (review.interaction, number)
        for collection in (self.db.dm_adventure_templates, self.db.dm_adventure_changes):
            if await collection.find_one({**scope.query(), "interactions": {"$in": ids}}, {"_id": 1}, session=session):
                raise Denied()
        audit = dict(
            scope=scope, owner_id=review.grant.actor.user_id, interactions=ids, at_ms=time.time_ns() // 1000000
        )
        if review.request.operation == "review":
            receipt = Approval(
                **audit, campaign_revision=campaign.revision, version=digest(plan.template), template=plan.template
            )
            await self.db.dm_adventure_templates.insert_one(receipt.dict(), session=session)
            return receipt
        change = Change(
            **audit, campaign_revision=campaign.revision + 1, before=campaign.adventure, after=plan.selection
        )
        result = await self.db.dm_campaigns.update_one(
            {**scope.query(), "revision": campaign.revision, "pending": None},
            {"$set": {"adventure": change.after.dict() if change.after else None}, "$inc": {"revision": 1}},
            session=session,
        )
        if result.modified_count != 1:
            raise Conflict()
        await self.db.dm_adventure_changes.insert_one(change.dict(), session=session)
        return change

    async def verify_receipt(self, actor, grant, receipt):
        await self.content._authorize(actor, grant)
        async with transaction(self.db) as session:
            campaign = await self._campaign(grant, session)
            collection = self.db.dm_adventure_changes if isinstance(receipt, Change) else self.db.dm_adventure_templates
            row = await collection.find_one(
                {**campaign.scope.query(), "owner_id": actor.user_id, "interactions": receipt.interactions[1]},
                {"_id": 0},
                session=session,
            )
            if not row or type(receipt).parse_obj(row) != receipt or receipt.campaign_revision != campaign.revision:
                raise Denied()
