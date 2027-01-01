"""Host shell only. One trusted declaration line followed by the exact private source on stdin."""

import asyncio
import os
import sys

from ai_dm.database.models import DiscordId, Scope
from ai_dm.ingestion import Declaration, Digest
from ai_dm.integrations.provider import document
from ai_dm.permissions import Actor, Denied, authorize


class Header(Declaration):
    host_id: DiscordId
    scope: Scope
    sha256: Digest


async def stage(setup, stream) -> None:
    line = await asyncio.to_thread(stream.readline, 4097)
    if not line.endswith(b"\n"):
        raise Denied()
    fields = document(line.decode(), 4096)
    if not isinstance(fields.get("scope"), dict):
        raise Denied()
    header = Header(**fields)
    actor = Actor(int(header.scope.guild_id), int(header.scope.channel_id), int(header.host_id))
    grant = await authorize(setup.store.authority, actor, "setup")
    if grant.campaign_id != header.scope.campaign_id:
        raise Denied()

    async def read(limit):
        return await asyncio.to_thread(stream.read, limit + 1)

    declaration = Declaration(**header.dict(exclude={"scope", "host_id", "sha256"}))
    await setup.library.stage(grant, declaration, read, expected=header.sha256)
    await setup._authorize(actor, grant)


async def main():
    from motor.motor_asyncio import AsyncIOMotorClient
    from ai_dm.database.setup import SetupService
    from ai_dm.database.store import Store

    client = AsyncIOMotorClient(os.environ["MONGO_URL"], retryWrites=False)
    try:
        await stage(SetupService(await Store.open(client.avrae)), sys.stdin.buffer)
    finally:
        client.close()


if __name__ == "__main__":
    from scripts.selfhost.bootstrap import configure

    try:
        configure()
        asyncio.run(main())
    except Exception:
        sys.exit("No staging acknowledgement. Check private setup status, access, declaration and supported formats.")
    print("Staged privately. No gameplay change.")
