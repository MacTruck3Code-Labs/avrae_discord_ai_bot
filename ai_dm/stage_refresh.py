"""Private host-only offline intake. Read the host review line followed by exact Avrae export bytes."""

import asyncio
import os
import sys

from ai_dm.integrations.provider import document
from ai_dm.permissions import Actor, OperatorRole, authorize, Denied
from ai_dm.refresh import Approval, ConflictError


async def stage(store, host_id: int, stream):
    from ai_dm.integrations.beyond import LIMIT, project

    line = await asyncio.to_thread(stream.readline, 8193)
    approval = Approval(**document(line.decode(), 8192))
    actor = Actor(int(approval.scope.guild_id), int(approval.scope.channel_id), host_id)
    grant = await authorize(store.authority, actor, "setup")
    if grant.operator_role != OperatorRole.HOST or grant.campaign_id != approval.scope.campaign_id:
        raise Denied()
    raw = await asyncio.to_thread(stream.read, LIMIT + 1)
    candidate = await asyncio.to_thread(project, approval, host_id, raw)
    await store.stage_refresh(actor, grant, candidate)


async def main():
    from motor.motor_asyncio import AsyncIOMotorClient
    from ai_dm.database.store import Store

    client = AsyncIOMotorClient(os.environ["MONGO_URL"], retryWrites=False)
    try:
        await stage(Store(client.avrae), int(sys.argv[1]), sys.stdin.buffer)
    finally:
        client.close()


if __name__ == "__main__":
    from scripts.selfhost.bootstrap import configure

    try:
        configure()
        asyncio.run(main())
    except ConflictError as error:
        sys.exit(str(error))
    except Exception:
        sys.exit("No staging acknowledgement. Check host, association, approval, source version and supported format.")
    print("Staged for private player review. No gameplay change.")
