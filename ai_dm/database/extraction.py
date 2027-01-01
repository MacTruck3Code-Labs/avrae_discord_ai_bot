"""Owner-only snapshots. A single transaction makes candidates and their private index visible together."""

import asyncio
import hashlib
import re

from bson import BSON
from pymongo.errors import BulkWriteError

from ai_dm import source_volume
from ai_dm.database.library import Job, Library
from ai_dm.database.schema import Conflict, WriteConflict, content_fence, transaction
from ai_dm.extraction import Candidate, MAX_RECORDS, VERSION, normalize, resolve
from ai_dm.ingestion import Declaration, LIMITS
from ai_dm.permissions import Denied, Grant


def _scope(job: Job) -> dict:
    return dict(
        scope=job.scope.dict(),
        owner_id=job.owner_id,
        visibility=job.visibility,
        edition=job.declaration.edition,
        version=VERSION,
    )


def _key(number: str, job: Job) -> dict:
    # Bind results to the complete staged record, including rights, retention and physical references.
    binding = hashlib.sha256(job.json(sort_keys=True).encode()).hexdigest()
    return dict(**_scope(job), job_id=number, sha256=job.sha256, binding=binding)


def _lookup(job: Job, number: str | None = None) -> dict:
    """Match the dotted scope fields that lead the compound indexes."""
    query = _key(number, job) if number is not None else _scope(job)
    del query["scope"]
    return {**job.scope.query(), **query}


def _terms(name: str | None, text: str) -> list[str]:
    # Split before lowercasing. Only complete ASCII runs qualify, even next to underscores.
    return sorted({
        token.lower()
        for value in (name or "", text)
        for token in re.findall(r"[A-Za-z0-9]+", value)
        if len(token) <= 48
    })


def _prepare(number: str, job: Job, raw: bytes):
    rows, texts = normalize(raw, job.declaration, job.sha256, job.pages, job.object_key)
    key = _key(number, job)
    result = dict(**key, records=[row.dict() for row in rows], names=sorted({r.name_key for r in rows if r.name_key}))
    index = []
    remaining = 16384
    for row, text in zip(rows, texts):
        terms = _terms(row.name, text)
        remaining -= len(terms)
        if remaining < 0:
            raise ValueError("Index term limit")
        index.append(dict(**key, candidate_id=row.candidate_id, text=text, terms=terms))
    return result, index


class Extractions:
    def __init__(self, library: Library):
        self.library = library
        self.setup = library.setup
        self.db = self.setup.db

    async def _job(self, grant: Grant, number: str, declaration: Declaration, session) -> Job:
        if type(number) is not str or not re.fullmatch("[0-9a-f]{32}", number):
            raise Denied()
        scope = await self.library._scope(grant, session, declaration)
        row = await self.library.jobs.find_one(
            {
                **scope.query(),
                "_id": number,
                "owner_id": grant.actor.user_id,
                "visibility": "owner",
                "state": "staged",
                "declaration.rights": "local-processing",
                "declaration.edition": declaration.edition,
            },
            {"_id": 0},
            session=session,
        )
        if not row:
            raise Denied()
        job = self.library._check(row, scope, grant.actor.user_id)
        if job.declaration != declaration or job.size > LIMITS[declaration.format]:
            raise Denied()
        return job

    async def _current(self, grant, number, declaration):
        await self.setup._authorize(grant.actor, grant)
        async with transaction(self.db) as session:
            return await self._job(grant, number, declaration, session)

    async def _save(self, grant, number, job, result, index, *, insert):
        await self.setup._authorize(grant.actor, grant)
        async with transaction(self.db) as session:
            if job != await self._job(grant, number, job.declaration, session):
                raise Denied()
            key = _lookup(job, number)
            existing = await self.db.dm_extractions.find_one(key, {"_id": 0}, session=session)
            if existing is None:
                if not insert:
                    raise Conflict()
                await content_fence(self.db, job.scope, session)
                await self.db.dm_extractions.insert_one(dict(result), session=session)
                try:
                    await self.db.dm_source_index.insert_many([dict(row) for row in index], session=session)
                except BulkWriteError:
                    # Bulk error details include the original prose. Never propagate them.
                    raise Conflict() from None
                return
            await self.verify(key, existing, result, index, session)

    async def verify(self, key, existing, result, index, session):
        # Byte comparison also distinguishes boolean or float substitutions for integers.
        if not existing or BSON.encode(existing) != BSON.encode(result):
            raise Conflict()
        saved = await self.db.dm_source_index.find(key, {"_id": 0}, session=session).to_list(MAX_RECORDS + 1)
        if sorted(saved, key=lambda r: r["candidate_id"]) != sorted(index, key=lambda r: r["candidate_id"]):
            raise Conflict()

    async def extract(self, grant: Grant, number: str, declaration: Declaration) -> None:
        declaration = Declaration.parse_obj(declaration)
        async with self.library.slots:
            job = await self._current(grant, number, declaration)
            raw = await asyncio.to_thread(
                source_volume.read, self.library.root, job.scope, job.owner_id, job.sha256, job.size
            )
            if job != await self._current(grant, number, declaration):
                raise Denied()
            result, index = await asyncio.to_thread(_prepare, number, job, raw)
            for attempt in range(4):
                try:
                    return await self._save(grant, number, job, result, index, insert=True)
                except WriteConflict:
                    # A different job in this campaign may have committed. Only retry known aborts.
                    if attempt == 3:
                        raise
                    await asyncio.sleep(0.01 * (attempt + 1))
                except Conflict:
                    return await self._save(grant, number, job, result, index, insert=False)

    async def _conflicts(self, job: Job, number: str, names: list[str], session) -> set[str]:
        """Compare both sides at inspection time, independent of concurrent commit order."""
        if not names:
            return set()
        query = {**_lookup(job), "job_id": {"$ne": number}, "names": {"$in": names}}
        others = await self.db.dm_extractions.find(
            query, {"names": 1, "job_id": 1, "binding": 1}, session=session
        ).to_list(33)
        if len(others) > 32:
            raise Denied()
        external = set()
        for other in others:
            ref = other["job_id"]
            if type(ref) is not str or not re.fullmatch("[0-9a-f]{32}", ref):
                raise Denied()
            source = await self.library.jobs.find_one(
                {
                    **job.scope.query(),
                    "owner_id": job.owner_id,
                    "_id": ref,
                    "state": "staged",
                    "visibility": "owner",
                    "declaration.rights": "local-processing",
                    "declaration.edition": job.declaration.edition,
                },
                {"_id": 0},
                session=session,
            )
            if not source:
                raise Denied()
            verified = self.library._check(source, job.scope, job.owner_id)
            if _key(ref, verified)["binding"] != other["binding"]:
                raise Denied()
            external.update(other["names"])
        return external

    async def report(
        self, grant: Grant, number: str, declaration: Declaration, term: str | None = None
    ) -> tuple[Candidate, ...]:
        declaration = Declaration.parse_obj(declaration)
        if term is not None and (type(term) is not str or not re.fullmatch("[a-z0-9]{1,48}", term)):
            raise Denied()
        await self.setup._authorize(grant.actor, grant)
        async with transaction(self.db) as session:
            job = await self._job(grant, number, declaration, session)
            key = _lookup(job, number)
            result = await self.db.dm_extractions.find_one(key, session=session)
            if not result or not 1 <= len(result["records"]) <= MAX_RECORDS:
                raise Denied()
            external = await self._conflicts(job, number, result["names"], session)
            records = resolve([Candidate.parse_obj(row) for row in result["records"]], external)
            if term is not None:
                matches = await self.db.dm_source_index.find(
                    {**key, "terms": term}, {"candidate_id": 1}, session=session
                ).to_list(MAX_RECORDS)
                ids = {match["candidate_id"] for match in matches}
                records = tuple(row for row in records if row.candidate_id in ids)
        if job != await self._current(grant, number, declaration):
            raise Denied()
        return records
