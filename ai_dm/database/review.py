"""Host-private reviews of real extraction jobs. Append decisions only, never install content."""

import asyncio
from dataclasses import dataclass
import time
from typing import Literal
from weakref import WeakValueDictionary

from pydantic import conint, root_validator

from ai_dm import content_review as content, source_volume
from ai_dm.database.extraction import Extractions, _lookup, _prepare
from ai_dm.database.library import Job, Library
from ai_dm.database.models import DiscordId, Record, Revision, Scope
from ai_dm.database.schema import Conflict, content_fence, transaction
from ai_dm.extraction import Candidate, resolve
from ai_dm.ingestion import Digest
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole
from ai_dm.rules import Approval, Catalog, CitedDefinition, EditionSource


class Decision(Record):
    scope: Scope
    owner_id: DiscordId
    job_id: content.JobId
    operation: Literal["corrected", "approved"]
    revision: Revision
    campaign_revision: Revision
    digest: Digest
    interactions: tuple[DiscordId, DiscordId]
    at_ms: conint(strict=True, gt=0, lt=2**63)
    payload: content.Selection | content.Correction

    @root_validator(skip_on_failure=True)
    def bound(cls, v):
        data = v["payload"]
        if (
            content.digest(data) != v["digest"]
            or len(set(v["interactions"])) != 2
            or (v["operation"] == "approved") != isinstance(data, content.Selection)
        ):
            raise ValueError("Invalid content decision")
        if isinstance(data, content.Selection):
            proposal = data.proposal
            if (proposal.job.scope, proposal.job.owner_id, proposal.job_id) != (v["scope"], v["owner_id"], v["job_id"]):
                raise ValueError("Wrong source")
        return v

    def check_catalog(self, rules=None) -> Catalog | None:
        """Materialize host-only #22 citations from a confirmed receipt. No campaign pin or permission to play."""
        data = self.payload
        if not isinstance(data, content.Selection) or not data.checks:
            return None
        rules = rules or data.rules
        rows = {r.candidate_id: r for r in data.proposal.records}
        definitions = []
        for check in data.checks:
            row = rows[check.definition_id]
            audit = None
            if check.approval_id:
                audit = Approval(
                    scope=self.scope,
                    host=self.owner_id,
                    decision_id=check.approval_id,
                    approved_at_ms=self.at_ms,
                    decision="approved",
                    digest=self.digest,
                )
            cited = CitedDefinition(
                **check.copy(update={"rules": rules}).dict(),
                page=row.page,
                title=row.name,
                visibility="host",
                source_revision=self.digest,
                audit=audit
            )
            if audit:
                cited = cited.copy(update={"audit": audit.copy(update={"digest": cited.digest})})
            definitions.append(cited)
        source = EditionSource(
            rules=rules,
            source_id=data.checks[0].source_id,
            origin="synthetic",
            revision=self.digest,
            compatible_with=data.rules.edition,
            excluded=False,
            locators=tuple(d.locator for d in definitions),
        )
        return Catalog(scope=self.scope, host=self.owner_id, rules=rules, definitions=definitions, sources=[source])


@dataclass(frozen=True)
class Snapshot:
    job: Job
    revision: int
    report: content.Report
    correction: content.Correction | None
    receipt: Decision | None

    @property
    def payload(self):
        return self.correction or self.report.selection


@dataclass(frozen=True)
class Review:
    request: content.Request
    grant: Grant
    interaction: int
    deadline: float
    snapshot: Snapshot


def _number(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise Denied()


def _evaluate(request, job, result, external, history):
    originals = rows = tuple(Candidate.parse_obj(r) for r in result["records"])
    key = result["binding"]
    if len(history) > content.MAX_EDITS:
        raise Denied()
    for n, doc in enumerate(history, 1):
        decision = Decision.parse_obj(doc)
        change = decision.payload
        if decision.revision != n or change != content.correct(rows, key, change.edit):
            raise Denied()
        rows = content.revise(rows, change)
        key = decision.digest
    edit = None
    if request.edit:
        if request.revision != len(history):
            raise Denied()
        edit = content.correct(rows, key, request.edit)
    current = resolve(list(rows), external)
    report = content.validate(request, job, result["binding"], key, originals, current)
    return report, edit


class ContentService:
    def __init__(self, library: Library):
        self.library = library
        self.extractions = Extractions(library)
        self.setup = library.setup
        self.db = self.setup.db
        self._live = WeakValueDictionary()
        self._prepared = WeakValueDictionary()

    async def _authorize(self, actor, grant):
        if grant.operator_role is not OperatorRole.HOST or grant.actor != actor:
            raise Denied()
        await self.setup._authorize(actor, grant)

    async def _original(self, actor, grant, request):
        await self._authorize(actor, grant)
        async with transaction(self.db) as session:
            scope = await self.library._scope(grant, session)
            row = await self.library.jobs.find_one(
                {**scope.query(), "_id": request.job_id, "owner_id": actor.user_id}, {"_id": 0}, session=session
            )
            if not row:
                raise Denied()
            job = self.library._check(row, scope, actor.user_id)
            await self.extractions._job(grant, request.job_id, job.declaration, session)
            if not await self.db.dm_extractions.find_one(_lookup(job, request.job_id), {"_id": 1}, session=session):
                raise Denied()
        # No filesystem or parser work inside a transaction. Use exactly the extraction worker and limits.
        raw = await asyncio.to_thread(source_volume.read, self.library.root, scope, actor.user_id, job.sha256, job.size)
        result, index = await asyncio.to_thread(_prepare, request.job_id, job, raw)
        return job, result, index

    async def _snapshot(self, grant, request, original, session):
        job, result, index = original
        number = request.job_id
        if job != await self.extractions._job(grant, number, job.declaration, session):
            raise Denied()
        key = _lookup(job, number)
        saved = await self.db.dm_extractions.find_one(key, {"_id": 0}, session=session)
        await self.extractions.verify(key, saved, result, index, session)
        external = await self.extractions._conflicts(job, number, result["names"], session)
        query = {**job.scope.query(), "owner_id": job.owner_id, "job_id": number}
        history = (
            await self.db.dm_content_decisions.find({**query, "operation": "corrected"}, {"_id": 0}, session=session)
            .sort("revision", 1)
            .to_list(content.MAX_EDITS + 1)
        )
        report, edit = await asyncio.to_thread(_evaluate, request, job, result, external, history)
        receipt = None
        if report.selection:
            row = await self.db.dm_content_decisions.find_one(
                {**query, "digest": content.digest(report.selection)}, {"_id": 0}, session=session
            )
            if row:
                receipt = Decision.parse_obj(row)
                if receipt.revision != len(history) or receipt.payload != report.selection:
                    raise Denied()
                receipt.check_catalog()
        return Snapshot(job, len(history), report, edit, receipt)

    async def _read(self, actor, grant, request):
        async with self.library.slots:
            original = await self._original(actor, grant, request)
            async with transaction(self.db) as session:
                snapshot = await self._snapshot(grant, request, original, session)
            await self._authorize(actor, grant)
            return snapshot

    async def approved(self, actor: Actor, grant: Grant, instruction: str) -> Decision:
        """Later publication can request a verified receipt for an explicit selection, never by digest alone."""
        request = content.parse(instruction)
        if not request.choices:
            raise Denied()
        snapshot = await self._read(actor, grant, request)
        if not snapshot.receipt:
            raise Denied()
        return snapshot.receipt

    async def prepare(self, actor: Actor, grant: Grant, interaction: int, instruction: str) -> Review:
        _number(interaction)
        request = content.parse(instruction)
        snapshot = await self._read(actor, grant, request)
        if interaction in self._live or interaction in self._prepared:
            raise Denied()
        review = Review(request, grant, interaction, time.monotonic() + 120, snapshot)
        self._prepared[interaction] = review
        return review

    async def verify_display(self, actor, grant, review):
        if review.grant != grant or review.snapshot != await self._read(actor, grant, review.request):
            raise Denied()
        if time.monotonic() >= review.deadline:
            raise Denied()

    async def verify_receipt(self, actor, grant, review, receipt):
        await self._authorize(actor, grant)
        async with transaction(self.db) as session:
            job = await self.extractions._job(grant, review.request.job_id, review.snapshot.job.declaration, session)
            row = await self.db.dm_content_decisions.find_one(
                {
                    **job.scope.query(),
                    "owner_id": actor.user_id,
                    "job_id": review.request.job_id,
                    "digest": receipt.digest,
                },
                {"_id": 0},
                session=session,
            )
            if job != review.snapshot.job or not row or Decision.parse_obj(row) != receipt:
                raise Denied()
        await self._authorize(actor, grant)

    def delivered(self, review: Review):
        """The transport retains the exact object only after a successful ephemeral send."""
        if (
            self._prepared.get(review.interaction) is not review
            or not review.snapshot.payload
            or review.snapshot.receipt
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

    async def finish(
        self, actor: Actor, grant: Grant, number: int, review: Review, *, confirm: bool
    ) -> Decision | None:
        await self._authorize(actor, grant)
        self._check(grant, number, review)
        if type(confirm) is not bool:
            raise Denied()
        if not confirm:
            del self._live[review.interaction]
            return None
        try:
            async with self.library.slots:
                original = await self._original(actor, grant, review.request)
                async with transaction(self.db) as session:
                    current = await self._snapshot(grant, review.request, original, session)
                    self._check(grant, number, review)
                    if current.receipt and current.payload == review.snapshot.payload:
                        return current.receipt
                    if current != review.snapshot or current.payload is None:
                        raise Denied()
                    await content_fence(self.db, current.job.scope, session)
                    receipt = Decision(
                        scope=current.job.scope,
                        owner_id=actor.user_id,
                        job_id=review.request.job_id,
                        operation="corrected" if current.correction else "approved",
                        revision=current.revision + int(bool(current.correction)),
                        campaign_revision=grant.revision,
                        digest=content.digest(current.payload),
                        payload=current.payload,
                        interactions=(review.interaction, number),
                        at_ms=time.time_ns() // 1000000,
                    )
                    receipt.check_catalog()
                    await self.db.dm_content_decisions.insert_one(receipt.dict(), session=session)
                    if current.job != await self.extractions._current(
                        grant, review.request.job_id, current.job.declaration
                    ):
                        raise Denied()
                    self._check(grant, number, review)
                    return receipt
        except Conflict:
            # Read a concurrent approval only. Never retry an ambiguous commit or apply an edit twice.
            saved = await self._read(actor, grant, review.request)
            if saved.receipt and saved.payload == review.snapshot.payload:
                return saved.receipt
            raise
