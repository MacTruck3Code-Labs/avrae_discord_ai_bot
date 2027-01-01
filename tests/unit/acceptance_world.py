"""Disposable two-channel M5 saves for the offline model acceptance harness."""

import json
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from copy import deepcopy
from dataclasses import replace
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from ai_dm import source_upload, source_volume
from ai_dm.commands import verify_managed_registration
from ai_dm.database.models import CampaignState
from ai_dm.database.store import Store
from ai_dm.integrations.avrae import import_local
from ai_dm.narration import Fact
from scripts.selfhost.bootstrap import bind_store
from tests.selfhost.persistence import A, B, HOST, OTHER, PEER, PLAYER, local_pc, synthetic_interaction, world_adventure
from tests.unit.managed_commands_test import registered_cog
from tests.unit.managed_mechanics_test import Table

SHELF = "Oak bookshelf"
CLUE = "A blue ribbon marks a page."
OTHER_CLUE = "A violet seal marks a page."
HIDDEN = ("Hidden panel", "Ivory token", "Recover the chart", "lookout", "distant bell", "Copper disc")


@contextmanager
def fixed_die():
    # Limit the patch to the engine. Never seed or patch the transport's random generator.
    with patch("d20.expression.random") as engine:
        engine.randrange.return_value = 17
        yield engine.randrange


def require(condition):
    if not condition:
        raise AssertionError("acceptance check failed")


@asynccontextmanager
async def transaction(db):
    # Host confirmation reauthorizes through an independent reader before commit.
    if db.active:
        pending = vars(db).copy()
        vars(db).update(db.before)
        db.active = True
        try:
            yield db
        finally:
            vars(db).update(pending)
        return
    db.before = deepcopy(vars(db))
    db.active = True
    try:
        yield db
    except BaseException:
        vars(db).update(db.before)
        raise
    finally:
        db.active = False
        del db.before


class WorldRows(Table):
    """Additional Motor operations for source jobs, setup receipts and latest journal reads."""

    @classmethod
    def matches(cls, row, query):
        if "interactions" in query:
            query = query.copy()
            ids = query.pop("interactions")
            if not set(row["interactions"]).intersection(ids["$in"] if isinstance(ids, dict) else [ids]):
                return False
        return super().matches(row, query)

    async def find(self, query, projection=None, *, session):
        async for row in super().find(query, projection, session=session):
            if projection == {"_id": 0}:
                row.pop("_id", None)
            yield row

    async def find_one(self, query, projection=None, *, session, sort=None):
        if not sort:
            return await super().find_one(query, projection, session=session)
        ((field, order),) = sort
        require(order == -1)
        rows = [r async for r in self.find(query, projection, session=session)]
        return max(rows, key=lambda r: r[field], default=None)

    async def insert_one(self, row, *, session):
        result = await super().insert_one(row, session=session)
        result.inserted_id = row.get("_id", result.inserted_id)
        return result

    async def replace_one(self, query, row, *, session):
        result = await super().replace_one(query, row, session=session)
        result.modified_count = result.matched_count
        return result


class Jobs(WorldRows):
    async def find_one(self, query, projection=None, *, session):
        return await super().find_one(query, projection or {}, session=session)

    def find(self, query, projection=None, *, session):
        if projection is not None:
            return super().find(query, projection, session=session)

        # One original per scope, already in recent-first order.
        async def to_list(limit):
            return [deepcopy(row) for row in self.rows if self.matches(row, query)][:limit]

        return SimpleNamespace(sort=lambda keys: SimpleNamespace(to_list=to_list))


def database():
    names = (
        "campaigns character_state content_epochs sourcebooks adventure_templates adventure_changes "
        "worlds scenes combat_state combat_submissions inventory action_journal outbox"
    )
    db = SimpleNamespace(active=False, **{"dm_" + name: WorldRows() for name in names.split()})
    db.dm_sourcebooks = Jobs()
    for scope in (A, B):
        party = (PLAYER.user_id, PEER.user_id)
        campaign = CampaignState(
            scope=scope,
            revision=1,
            rules=dict(edition="2014", release_id="empty-2014-v1"),
            settings=dict(party=party, manifest="empty", auto_decline_seconds=None),
            operators=[dict(user_id=HOST.user_id, role="host")],
        )
        db.dm_campaigns.rows.append(campaign.dict())
        db.dm_content_epochs.rows.append(dict(_id=scope.dict(), sequence=0))
        for owner, character in zip(party, ("same", "friend")):
            pc = local_pc(1).copy(update=dict(owner_id=owner, character_id=character))
            db.dm_character_state.rows.append(dict(import_local(pc).dict(), scope=scope.dict()))
    return db


def private(inter):
    require(inter.followup.send.await_count == 1)
    reply = inter.followup.send.await_args
    require(reply.kwargs.get("ephemeral") is True)
    return reply.args[0], reply.kwargs.get("view")


def party(inter, actor, fact):
    require(inter.channel.send.await_count == 1 and inter.channel.send.await_args.args == (fact.value,))
    require((inter.channel.guild.id, inter.channel.id) == (actor.guild_id, actor.channel_id))


class Game:
    def __init__(self, db, ids, stack):
        self.db, self.ids = db, ids
        self.addAsyncCleanup = stack.push_async_callback
        self.cog = registered_cog(self)
        self.cog.bot.mdb = db

    async def bind(self, provider=None):
        with patch.object(Store, "open", return_value=Store(self.db)):
            await bind_store(self.cog.bot, tool_provider=provider)
        verify_managed_registration(self.cog.bot)

    async def slash(self, actor, text, *, number=None, setup=False, attachment=None):
        options = dict(instruction=text, attachment=attachment) if setup else dict(action=text)
        inter = synthetic_interaction(self.cog, actor, number or next(self.ids), **options)
        await self.cog.bot.get_slash_command("avrae-setup" if setup else "avrae-dm").invoke(inter)
        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        return inter

    async def click(self, actor, view, label, number=None, *, observe=None):
        button = next(b for b in view.children if b.label == label)
        inter = synthetic_interaction(self.cog, actor, number or next(self.ids))
        if observe:
            inter.channel.send.side_effect = observe
            inter.followup.send.side_effect = observe
        inter.data.custom_id = button.custom_id
        await button.callback(inter)
        return inter

    async def select(self, actor, clue):
        host = replace(HOST, channel_id=actor.channel_id)
        graph = world_adventure()
        graph["locations"][1]["terrain"][0]["label"] = SHELF
        graph["checks"][0]["target"] = SHELF
        graph["secrets"][0]["text"] = clue
        with patch.object(source_upload, "read_attachment", return_value=json.dumps(graph).encode()):
            upload = await self.slash(
                host,
                "stage 2014 adventure tower local-processing host-record",
                setup=True,
                attachment=SimpleNamespace(),
            )
        require(not upload.channel.send.await_count)
        job = private(upload)[0].split("`")[1]

        async def confirm(text, label):
            menu = await self.slash(host, text, setup=True)
            receipt = await self.click(host, private(menu)[1], label)
            require(not menu.channel.send.await_count and not receipt.channel.send.await_count)
            return private(receipt)[0]

        version = (await confirm(f"review adventure {job}", "Approve template")).split("`")[1]
        receipt = await confirm(
            f"activate adventure {version} search {actor.user_id},{PEER.user_id}", "Activate template"
        )
        require("Selection saved" in receipt)
        start = await self.slash(actor, "Begin the adventure")
        party(start, actor, Fact.ARRIVE)
        require("Room study · 0 minutes" in private(start)[0])

    async def look(self, actor):
        inter = await self.slash(actor, "Look around")
        require(not inter.channel.send.await_count)
        return private(inter)[0]


@asynccontextmanager
async def saves():
    """Stage once. Each trial boots a new bot and Store over its own copy of both saves."""
    ids = count(1000)
    async with AsyncExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(source_volume, "ROOT", root))
        for module in ("store", "worlds", "adventures", "library", "setup"):
            stack.enter_context(patch(f"ai_dm.database.{module}.transaction", transaction))
        db = database()
        async with AsyncExitStack() as original:
            game = Game(db, ids, original)
            await game.bind()
            await game.select(PLAYER, CLUE)
            await game.select(OTHER, OTHER_CLUE)
            with fixed_die():
                found = await game.slash(OTHER, "Search the oak bookshelf")
            party(found, OTHER, Fact.SEARCH)
            require(OTHER_CLUE in private(found)[0])
        left, right = db.dm_worlds.rows
        require(left["start"]["version"] != right["start"]["version"])
        require((left["minutes"], right["minutes"]) == (0, 1))

        @asynccontextmanager
        async def restart():
            async with AsyncExitStack() as fresh:
                session = Game(deepcopy(db), ids, fresh)
                await session.bind()
                yield session

        yield restart
