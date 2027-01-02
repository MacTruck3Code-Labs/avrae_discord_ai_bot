"""Headless bootstrap. No Discord login. Model access is disabled by default."""

import asyncio
import os
from pathlib import Path
import re
import signal

SECRET_DIR = Path("/run/secrets")
FIXTURE = {
    "key": "books",
    "object": [{
        "id": 900000001,
        "name": "Synthetic bootstrap source",
        "slug": "bootstrap-fixture",
        "source": "SYNTHETIC",
        "url": "",
        "isFree": True,
    }],
}
FORBIDDEN = (
    "DISCORD_BOT_TOKEN",
    "DD_SERVICE",
    "DDB_AUTH_SERVICE_URL",
    "DDB_AUTH_SECRET",
    "DDB_AUTH_WATERDEEP_SECRET",
    "LAUNCHDARKLY_SDK_KEY",
    "KAFKA_BOOTSTRAP_SERVER",
    "KAFKA_API_KEY",
    "KAFKA_API_SECRET",
    "NLP_KINESIS_DELIVERY_STREAM",
    "GOOGLE_SERVICE_ACCOUNT",
    "DICECLOUD_USER",
    "DICECLOUD_PASS",
    "DICECLOUD_TOKEN",
    "DICECLOUDV2_USER",
    "DICECLOUDV2_PASS",
    "DBL_TOKEN",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
)


def read_secret(directory, name):
    value = (directory / name).read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError(f"Invalid {name} secret format")
    return value


def configure(directory=SECRET_DIR, environ=os.environ, mongo_host="mongo:27017", redis_host="redis:6379"):
    if environ.get("AVRAE_SELF_HOSTED") != "1":
        raise ValueError("Explicit self-hosted mode required")
    if any(environ.get(k) for k in FORBIDDEN):
        raise ValueError("External credentials or service configuration are forbidden in M1")
    if any(environ.get(k) for k in ("MONGO_URL", "REDIS_URL", "MONGODB_DB_NAME")):
        raise ValueError("Unexpected external database configuration in M1")
    mongo = read_secret(directory, "mongo_app")
    redis = read_secret(directory, "redis_app")
    environ.update({
        "MONGO_URL": f"mongodb://avrae_app:{mongo}@{mongo_host}/avrae?replicaSet=avrae-rs",
        "MONGODB_DB_NAME": "avrae",
        "REDIS_URL": f"redis://:{redis}@{redis_host}/0",
        "NO_DICECLOUD": "1",
        "NO_DICECLOUDV2": "1",
        "AWS_EC2_METADATA_DISABLED": "true",
        "ENVIRONMENT": "development",
    })


async def verify_dependencies(bot):
    hello = await bot.mclient.admin.command("hello")
    if hello.get("setName") != "avrae-rs" or not hello.get("isWritablePrimary"):
        raise RuntimeError("Mongo replica set primary is not ready")
    # Authenticated write/read, not merely an unauthenticated ping.
    await bot.mdb.selfhost_health.update_one({"_id": "readiness"}, {"$set": {"ok": True}}, upsert=True)
    if not (await bot.mdb.selfhost_health.find_one({"_id": "readiness"})).get("ok"):
        raise RuntimeError("Mongo readiness read failed")
    await bot.rdb.set("selfhost:readiness", "ok", ex=15)
    if await bot.rdb.get("selfhost:readiness") != "ok":
        raise RuntimeError("Redis readiness read failed")


async def seed_fixture(bot, compendium):
    # Only an original synthetic record. Don't overwrite an existing catalog.
    collection = bot.mdb.static_data
    others = await collection.count_documents({"key": {"$ne": "books"}})
    if others or await collection.count_documents({"key": "books"}) > 1:
        raise RuntimeError("Non-bootstrap data is present; refusing to seed")
    existing = await collection.find_one({"key": "books"})
    if existing is None:
        await collection.insert_one(FIXTURE.copy())
    elif existing.get("object") != FIXTURE["object"]:
        raise RuntimeError("Non-bootstrap books are present; refusing to seed")
    await compendium.reload(bot.mdb)
    if not any(book.name == "Synthetic bootstrap source" for book in compendium.books):
        raise RuntimeError("Compendium fixture did not load")


async def bind_store(bot, *, tool_provider=None, tool_scopes=None, tool_limits=None):
    from ai_dm.association import AssociationService
    from ai_dm.commands import CommandService
    from ai_dm.coordinator import ActionCoordinator
    from ai_dm.database.setup import SetupService
    from ai_dm.database.store import Store
    from ai_dm.gameplay import GameplayService
    from ai_dm.integrations.tool_calls import ToolLimits

    store = await asyncio.wait_for(Store.open(bot.mdb), timeout=30)
    bot.get_cog("ManagedCommands").service = CommandService(
        store.authority,
        AssociationService(store),
        inventory_count=store.inventory_count,
        gameplay=GameplayService(store),
        configuration=SetupService(store),
        lookup_rules=store.lookup_rules,
        coordinator=(
            ActionCoordinator(store, tool_provider, tool_limits or ToolLimits(), scopes=tool_scopes)
            if tool_provider is not None
            else None
        ),
    )
    return store


async def bind_runtime(bot, *, trial=None, observe=None):
    from ai_dm.integrations.chat_api import configured_api
    from ai_dm.integrations.provider import ChatCompletions

    api = await configured_api(os.environ, SECRET_DIR, trial=trial)
    if api is None:
        return await bind_store(bot)
    post = api.post if observe is None else observe(api.post)
    return await bind_store(
        bot,
        tool_provider=ChatCompletions(api.model, post),
        tool_scopes=api.scopes,
        tool_limits=trial.limits if trial is not None else None,
    )


async def serve(bot, compendium, port=8080):
    from aiohttp import web

    await asyncio.wait_for(verify_dependencies(bot), timeout=20)
    await asyncio.wait_for(seed_fixture(bot, compendium), timeout=20)
    await bind_runtime(bot)
    app = web.Application()

    async def ready(_):
        try:
            await asyncio.wait_for(verify_dependencies(bot), timeout=2)
            return web.Response(text="ready")
        except Exception:
            return web.Response(status=503, text="not ready")

    app.router.add_get("/ready", ready)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print("M1 headless Avrae readiness: authenticated Mongo, Redis, synthetic source; no Discord login", flush=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        await runner.cleanup()


def main():
    configure()
    # Import after enforcing the environment; importing dbot constructs the inherited bot and cogs.
    from dbot import bot
    from gamedata.compendium import compendium

    try:
        from ai_dm.commands import verify_managed_registration

        verify_managed_registration(bot)
        bot.loop.run_until_complete(serve(bot, compendium))
    finally:
        bot.loop.run_until_complete(bot.close())


if __name__ == "__main__":
    main()
