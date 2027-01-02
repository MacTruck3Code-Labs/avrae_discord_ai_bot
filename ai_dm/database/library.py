"""Host-private staging. No writes to campaign, manifest, review, gameplay or outbox collections."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import re
import secrets
from typing import Awaitable, Callable, Literal

from pydantic import Field, conint, validator

from ai_dm.database.models import DiscordId, Record, Revision, Scope
from ai_dm.database.schema import Conflict, transaction
from ai_dm.ingestion import Declaration, Digest, LIMITS, inspect_source
from ai_dm.permissions import Denied, Grant, OperatorRole
from ai_dm import source_volume


class Job(Record):
    scope: Scope
    owner_id: DiscordId
    revision: Revision
    declaration: Declaration
    origin: Literal["cli", "setup"]
    interaction_id: DiscordId | None = Field(...)
    sha256: Digest
    object_key: Digest
    size: conint(strict=True, gt=0, le=max(LIMITS.values()))
    pages: tuple[conint(strict=True, gt=0, le=999999), ...]
    created: datetime
    retention: Literal["host-managed"]
    visibility: Literal["owner"]
    state: Literal["staged"]

    @validator("scope", "declaration", pre=True)
    def object_only(cls, value):
        if not isinstance(value, (dict, Scope, Declaration)):
            raise ValueError("Invalid metadata")
        return value


class Library:
    def __init__(self, setup, root: Path | None = None):
        self.setup = setup
        self.root = root or source_volume.ROOT
        self.jobs = setup.db.dm_sourcebooks
        self.slots = asyncio.Semaphore(2)

    async def _scope(self, grant: Grant, session, declaration=None):
        campaign, status = await self.setup._current(grant.actor, grant, session)
        if grant.operator_role is not OperatorRole.HOST or not status.settings or not status.rules:
            raise Denied()
        if declaration and (status.pending or declaration.edition != status.rules.edition):
            raise Denied()
        return campaign.scope

    async def _authorize(self, grant: Grant, declaration: Declaration) -> Scope:
        await self.setup._authorize(grant.actor, grant)
        async with transaction(self.setup.db) as session:
            return await self._scope(grant, session, declaration)

    @staticmethod
    def _check(row, scope, owner):
        job = Job.parse_obj(row)
        if (
            job.scope != scope
            or job.owner_id != owner
            or job.object_key != source_volume.object_key(scope, owner, job.sha256)
        ):
            raise Denied()
        return job

    async def recent(self, grant: Grant) -> tuple[tuple[str, str, int], ...]:
        await self.setup._authorize(grant.actor, grant)
        owner = grant.actor.user_id
        async with transaction(self.setup.db) as session:
            scope = await self._scope(grant, session)
            query = {**scope.query(), "owner_id": owner}
            rows = await self.jobs.find(query, session=session).sort([("created", -1), ("_id", -1)]).to_list(8)
            results = []
            for row in rows:
                number = row.pop("_id")
                if not isinstance(number, str) or not re.fullmatch("[0-9a-f]{32}", number):
                    raise Denied()
                job = self._check(row, scope, owner)
                results.append((number, job.declaration.format, job.size))
            return tuple(results)

    async def stage(
        self,
        grant: Grant,
        declaration: Declaration,
        read: Callable[[int], Awaitable[bytes]],
        *,
        interaction_id: int | None = None,
        expected: str | None = None,
    ) -> str:
        declaration = Declaration.parse_obj(declaration)
        owner = grant.actor.user_id
        async with self.slots:
            scope = await self._authorize(grant, declaration)
            raw = await read(LIMITS[declaration.format])
            await self._authorize(grant, declaration)
            source = await asyncio.to_thread(
                inspect_source, raw, declaration.format, expected, edition=declaration.edition
            )
            await self._authorize(grant, declaration)
            key = await asyncio.to_thread(source_volume.publish, self.root, scope, owner, raw, source)
        job = Job(
            scope=scope,
            owner_id=owner,
            declaration=declaration,
            revision=grant.revision,
            origin="setup" if interaction_id is not None else "cli",
            interaction_id=interaction_id,
            sha256=source.sha256,
            size=source.size,
            object_key=key,
            pages=source.pages,
            state="staged",
            retention="host-managed",
            visibility="owner",
            created=datetime.now(timezone.utc),
        )
        # On a concurrent insert, only acknowledge a fresh, exact match. Never replay an ambiguous commit.
        try:
            return await self._record(grant, job, insert=True)
        except Conflict:
            return await self._record(grant, job, insert=False)

    async def _record(self, grant: Grant, job: Job, *, insert: bool) -> str:
        await self.setup._authorize(grant.actor, grant)
        async with transaction(self.setup.db) as session:
            scope = await self._scope(grant, session, job.declaration)
            if scope != job.scope:
                raise Denied()
            query = {**scope.query(), "owner_id": job.owner_id, "sha256": job.sha256}
            row = await self.jobs.find_one(query, session=session)
            if row is not None:
                number = row.pop("_id")
                saved = self._check(row, scope, job.owner_id)
                if (
                    not isinstance(number, str)
                    or not re.fullmatch("[0-9a-f]{32}", number)
                    or (saved.declaration, saved.sha256, saved.size, saved.pages)
                    != (
                        job.declaration,
                        job.sha256,
                        job.size,
                        job.pages,
                    )
                ):
                    raise Denied()
                return number
            if not insert:
                raise Conflict()
            result = await self.jobs.insert_one({"_id": secrets.token_hex(16), **job.dict()}, session=session)
            return str(result.inserted_id)
