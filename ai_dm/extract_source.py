"""Private host-shell CLI. Only a trusted job selector on stdin, never a source path or untrusted body."""

import asyncio
import json
import os
import sys
from typing import Literal

from pydantic import constr

from ai_dm.database.extraction import Extractions
from ai_dm.database.models import DiscordId, Scope
from ai_dm.extraction import VERSION
from ai_dm.ingestion import Declaration
from ai_dm.integrations.provider import document
from ai_dm.permissions import Actor, Denied, OperatorRole, authorize

JobId = constr(strict=True, regex=r"^[a-f0-9]{32}\Z")
Term = constr(strict=True, regex=r"^[a-z0-9]{1,48}\Z")


class Request(Declaration):
    host_id: DiscordId
    scope: Scope
    job_id: JobId
    operation: Literal["extract", "status", "search"]
    term: Term | None


async def run(setup, stream) -> str:
    line = await asyncio.to_thread(stream.read, 4097)
    fields = document(line.decode(), 4096)
    if not isinstance(fields.get("scope"), dict):
        raise Denied()
    request = Request(**fields)
    if (request.operation == "search") != (request.term is not None):
        raise Denied()
    scope = request.scope
    actor = Actor(scope.guild_id, scope.channel_id, request.host_id)
    grant = await authorize(setup.store.authority, actor, "setup")
    if grant.campaign_id != scope.campaign_id or grant.operator_role is not OperatorRole.HOST:
        raise Denied()
    service = Extractions(setup.library)
    declaration = Declaration(**request.dict(include=set(Declaration.__fields__)))
    if request.operation == "extract":
        await service.extract(grant, request.job_id, declaration)
    rows = await service.report(grant, request.job_id, declaration, request.term)
    # Escaped, bounded JSON. Never render descriptions or source instructions.
    response = json.dumps(
        dict(job_id=request.job_id, edition=declaration.edition, version=VERSION, records=[row.dict() for row in rows]),
        ensure_ascii=True,
        sort_keys=True,
    )
    await setup._authorize(actor, grant)
    return response


async def main():
    from motor.motor_asyncio import AsyncIOMotorClient
    from ai_dm.database.setup import SetupService
    from ai_dm.database.store import Store

    client = AsyncIOMotorClient(os.environ["MONGO_URL"], retryWrites=False)
    try:
        service = SetupService(await Store.open(client.avrae))
        print(await run(service, sys.stdin.buffer))
    finally:
        client.close()


if __name__ == "__main__":
    from scripts.selfhost.bootstrap import configure

    try:
        configure()
        asyncio.run(main())
    except Exception:
        sys.exit("No private report. Check the job, access, declaration and extraction limits.")
