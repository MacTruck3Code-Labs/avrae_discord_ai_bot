"""T02/T04/T06 on the disposable authenticated M1 replica set only. Run on both sides of a bot restart."""

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from ai_dm.commands import (
    ALREADY_ASSOCIATED,
    ASSOCIATED,
    BLOCKED,
    DENIAL,
    DM_PENDING,
    PREVIEWS,
    UNSUPPORTED,
    VALIDATED,
    verify_managed_registration,
)
from ai_dm.intent import Inventory
from ai_dm.database.models import Campaign, Character, Checkpoint, Phase, Rules, Scope
from ai_dm.database.schema import Conflict, INDEXES, migrate
from ai_dm.permissions import Actor, Denied, OperatorRole
from scripts.selfhost.bootstrap import bind_store, configure

check = unittest.TestCase()
PLAYER = Actor(100000000000000001, 20, 100000000000000003)
OTHER = Actor(PLAYER.guild_id, 21, PLAYER.user_id)
PEER = Actor(PLAYER.guild_id, 20, 4)
HOST = Actor(PLAYER.guild_id, 20, 5)
DELEGATE = Actor(PLAYER.guild_id, 20, 6)
RULES = Rules(edition="2014", release_id="synthetic-v1")
A = Scope(guild_id=PLAYER.guild_id, channel_id=20, campaign_id="smoke-a")
B = Scope(guild_id=PLAYER.guild_id, channel_id=21, campaign_id="smoke-b")
PC = Character(character_id="pc", owner_id=PLAYER.user_id, hp=20)
START = Phase(action_id="one", phase_id="roll")


def prepared(**changes):
    values = dict(
        scope=A,
        rules=RULES,
        revision=0,
        character_id="pc",
        interaction_id=10,
        phase=START,
        hp=18,
        waiting=True,
        rolls=[{"roll_id": "check", "total": 15}],
        costs=[{"resource_id": "hp", "amount": 2}],
    )
    return Checkpoint(**{**values, **changes})


async def command(cog, actor, expected, action="synthetic", interaction_id=100000000000000777, fail=False):
    interaction = SimpleNamespace(
        id=interaction_id,
        guild_id=actor.guild_id,
        channel_id=actor.channel_id,
        author=SimpleNamespace(id=actor.user_id),
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock(side_effect=TimeoutError if fail else None)),
        channel=SimpleNamespace(send=AsyncMock()),
    )
    await cog.dm.callback(cog, interaction, action)
    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    interaction.channel.send.assert_not_awaited()
    interaction.followup.send.assert_awaited_once_with(expected, ephemeral=True)


async def before_restart(bot, store):
    db = bot.mdb
    cog = bot.get_cog("ManagedCommands")
    await command(cog, PLAYER, DENIAL)
    campaign = Campaign(
        scope=A,
        rules=RULES,
        operators=[{"user_id": HOST.user_id, "role": "host"}, {"user_id": DELEGATE.user_id, "role": "delegated"}],
    )
    with check.assertRaises(Conflict):
        await store.provision(campaign, (PC, PC))
    check.assertIsNone(await db.dm_campaigns.find_one(A.query()))
    await store.provision(campaign, (PC, Character(character_id="peer", owner_id=PEER.user_id, hp=12)))
    await store.provision(Campaign(scope=B, rules=RULES, operators=()), (PC,))
    await command(cog, PLAYER, DM_PENDING)
    bad_binding = {"scope": {**A.dict(), "channel_id": 20.0}, "owner_id": 8, "character_id": "invalid", "hp": 1}
    bad = await db.dm_character_state.insert_one(bad_binding)
    await command(cog, Actor(PLAYER.guild_id, 20, 8), DENIAL)
    await db.dm_character_state.delete_one({"_id": bad.inserted_id})
    for actor in (HOST, Actor(2, 20, PLAYER.user_id), Actor(PLAYER.guild_id, 99, PLAYER.user_id)):
        await command(cog, actor, DENIAL)
    for actor, role in ((HOST, OperatorRole.HOST), (DELEGATE, OperatorRole.DELEGATED)):
        grant = await cog.service.dispatch(actor, "setup")
        check.assertEqual(grant.operator_role, role)
    for actor in (PLAYER, Actor(PLAYER.guild_id, 21, DELEGATE.user_id)):
        with check.assertRaises(Denied):
            await cog.service.dispatch(actor, "setup")
    old_operator = await cog.service.dispatch(DELEGATE, "setup")
    stale = await cog.service.dispatch(PLAYER, "dm")
    check.assertEqual(stale.campaign_id, A.campaign_id)
    for scope in (
        Scope(guild_id=A.guild_id, channel_id=B.channel_id, campaign_id=A.campaign_id),
        Scope(guild_id=A.guild_id, channel_id=A.channel_id, campaign_id=B.campaign_id),
    ):
        with check.assertRaises(Denied):
            await store.read(PLAYER, scope)
        with check.assertRaises(Denied):
            await store.commit(PLAYER, prepared(scope=scope))
    check.assertEqual((await store.read(PLAYER, A)).revision, 0)
    check.assertEqual((await store.read(OTHER, B)).revision, 0)
    for actor in (PEER, OTHER, HOST, Actor(2, 20, PLAYER.user_id)):
        with check.assertRaises(Denied):
            await store.commit(actor, prepared())
    for pin in (Rules(edition="2024", release_id=RULES.release_id), Rules(edition="2014", release_id="v2")):
        with check.assertRaises(Conflict):
            await store.commit(PLAYER, prepared(rules=pin))
    with check.assertRaises(Denied):
        await store.read(OTHER, A)

    # Force the LAST insert to fail after campaign, character and journal writes.
    blocker = {"scope": A.dict(), "phase": START.dict(), "status": "test-blocker"}
    inserted = await db.dm_outbox.insert_one(blocker)
    with check.assertRaises(Conflict):
        await store.commit(PLAYER, prepared())
    state = await store.read(PLAYER, A)
    check.assertEqual((state.revision, state.character, state.pending), (0, PC, None))
    check.assertIsNone(await store.recorded(PLAYER, A, START))
    await db.dm_outbox.delete_one({"_id": inserted.inserted_id})
    await store.commit(PLAYER, prepared())
    with check.assertRaises(Denied):
        await cog.service.dm(PLAYER, stale, "synthetic")
    with check.assertRaises(Denied):
        await cog.service.setup(DELEGATE, old_operator)
    check.assertIsNone(await store.recorded(PEER, A, START))
    check.assertIsNone((await store.read(PEER, A)).pending)
    with check.assertRaises(Denied):
        await store.read_for_plan(PEER, A, 123)  # Cannot plan past another player's private pending phase.
    check.assertEqual(await store.outstanding(PEER, A), [])
    with check.assertRaises(Conflict):
        await store.transition(PEER, A, START, "sending")
    with check.assertRaises(Conflict):
        await store.commit(PLAYER, prepared(revision=1, phase=Phase(action_id="two", phase_id="p"), interaction_id=11))
    await store.transition(PLAYER, A, START, "sending")
    check.assertEqual((await store.read(OTHER, B)).character, PC)
    check.assertIsNone(await store.recorded(OTHER, B, START))
    print("PASS T04: scoped authority and command, pins, stale grant, final-write rollback and pending isolation")

    # Identical PC, action and interaction IDs are independent across campaigns.
    race = await asyncio.gather(
        store.commit(OTHER, prepared(scope=B, waiting=False, hp=17)),
        store.commit(
            OTHER,
            prepared(scope=B, waiting=False, hp=15, phase=Phase(action_id="two", phase_id="roll"), interaction_id=11),
        ),
        return_exceptions=True,
    )
    check.assertEqual(sum(isinstance(item, Conflict) for item in race), 1, race)
    winner = next(item for item in race if not isinstance(item, Exception))
    check.assertEqual((await store.read(OTHER, B)).character.hp, winner.hp)
    for phase, interaction_id in (
        (winner.phase, 12),
        (Phase(action_id=winner.phase.action_id, phase_id="new"), 13),
        (Phase(action_id="another", phase_id="roll"), winner.interaction_id),
    ):
        with check.assertRaises(Conflict):
            await store.commit(OTHER, prepared(scope=B, revision=1, phase=phase, interaction_id=interaction_id))
    check.assertEqual(await db.dm_action_journal.count_documents(B.query()), 1)
    check.assertEqual(await db.dm_outbox.count_documents(B.query()), 1)
    check.assertEqual((await store.read(OTHER, B)).revision, 1)
    check.assertEqual((await store.read(PLAYER, A)).character.hp, 18)
    print("PASS T04/G09: concurrent CAS, duplicate scoped action, phase and interaction rejected")


async def after_restart(bot, store):
    await command(bot.get_cog("ManagedCommands"), PLAYER, DM_PENDING)
    state = await store.read(PLAYER, A)
    check.assertEqual((state.pending, state.revision, state.character.hp, state.rules), (START, 1, 18, RULES))
    original = await store.recorded(PLAYER, A, START)
    check.assertEqual(original.dict(exclude={"actor_id", "committed_revision"}), prepared().dict())
    check.assertEqual([item.status for item in await store.outstanding(PLAYER, A)], ["sending"])
    with check.assertRaises(Conflict):
        await store.transition(PLAYER, A, START, "sending")
    await store.transition(PLAYER, A, START, "uncertain")
    with check.assertRaises(Conflict):
        await store.transition(PLAYER, A, START, "sending")
    finish = prepared(
        revision=1,
        phase=Phase(action_id="one", phase_id="done"),
        previous_phase_id="roll",
        interaction_id=12,
        waiting=False,
        rolls=[],
        costs=[],
    )
    with check.assertRaises(Conflict):
        await store.commit(PEER, prepared(**{**finish.dict(), "character_id": "peer"}))
    with check.assertRaises(Conflict):
        await store.commit(PLAYER, prepared(**{**finish.dict(), "previous_phase_id": "other"}))
    await store.commit(PLAYER, finish)
    with check.assertRaises(Conflict):
        await store.commit(PLAYER, finish)
    check.assertIsNone((await store.read(PLAYER, A)).pending)
    check.assertEqual((await store.read(PLAYER, A)).revision, 2)
    check.assertEqual(await store.recorded(PLAYER, A, START), original)
    await store.transition(PLAYER, A, finish.phase, "sending")
    await store.transition(PLAYER, A, finish.phase, "delivered")
    with check.assertRaises(Conflict):
        await store.transition(PLAYER, A, finish.phase, "sending")
    check.assertEqual([item.status for item in await store.outstanding(PLAYER, A)], ["uncertain"])
    check.assertEqual([item.status for item in await store.outstanding(OTHER, B)], ["queued"])
    check.assertEqual((await store.read(OTHER, B)).revision, 1)
    check.assertEqual(await bot.mdb.dm_action_journal.count_documents(A.query()), 2)
    check.assertEqual(await bot.mdb.dm_outbox.count_documents(A.query()), 2)
    print("PASS G09/O01/O02: restart, scoped checkpoint recovery, single resume, no ambiguous delivery retry")


def local_pc(gold):
    return Character(
        character_id="same",
        owner_id=PLAYER.user_id,
        hp=16,
        staged=dict(
            name="Cinder",
            stats=dict(prof_bonus=2, strength=12, dexterity=14, constitution=11, intelligence=10, wisdom=8, charisma=9),
            ac=13,
            max_hp=18,
            temp_hp=0,
            coinpurse=dict(gp=gold, pp=0, sp=0, ep=0, cp=0),
            slots={"1": 1},
            max_slots={"1": 2},
            counters=[dict(name="Spark", value=1, maximum=2)],
        ),
    )


async def association(bot, store, stage):
    from ai_dm.integrations.avrae import Detached, Unsupported

    cog = bot.get_cog("ManagedCommands")
    action = "associate my character"
    await command(cog, PLAYER, DENIAL, action)  # M1.3-only PC has no staged sheet.
    for channel, gold in ((30, 4), (31, 9)):
        actor = Actor(PLAYER.guild_id, channel, PLAYER.user_id)
        scope = Scope(guild_id=actor.guild_id, channel_id=channel, campaign_id=f"local-{channel}")
        pc = local_pc(gold)
        if stage == "before":
            pin = RULES if channel == 30 else Rules(edition="2024", release_id="synthetic-v2")
            campaign = Campaign(scope=scope, rules=pin, operators=[{"user_id": HOST.user_id, "role": "host"}])
            await store.provision(campaign, (pc,))
            await command(cog, Actor(actor.guild_id, channel, HOST.user_id), DENIAL, action)
            await command(cog, actor, DM_PENDING, action + " -i")
            with check.assertRaises(Unsupported):
                Detached(await store.read(actor, scope))
            original = await store.read(actor, scope)
            with check.assertRaises(Conflict):
                await store.associate(actor, original, 42, local_pc(99).staged)
            check.assertEqual((await store.read(actor, scope)).revision, 0)
            # A duplicate outbox key rolls back the staged-to-active move and the whole checkpoint.
            blocker = await bot.mdb.dm_outbox.insert_one(
                {"scope": scope.dict(), "phase": {"action_id": "associate:42", "phase_id": "associate"}}
            )
            await command(cog, actor, DENIAL, action, interaction_id=42)
            check.assertEqual(await store.read(actor, scope), original)
            await bot.mdb.dm_outbox.delete_one({"_id": blocker.inserted_id})
            await command(cog, actor, ASSOCIATED, action, fail=channel == 31)
            with check.assertRaises(Conflict):
                await store.associate(actor, original, 42, pc.staged)
            if channel == 30:
                await store.commit(
                    actor,
                    prepared(
                        scope=scope,
                        character_id=pc.character_id,
                        hp=14,
                        revision=1,
                        waiting=False,
                    ),
                )
        await command(cog, actor, ALREADY_ASSOCIATED, action)
        await command(cog, actor, ALREADY_ASSOCIATED, "import my character", interaction_id=88)
        state = await store.read(actor, scope)
        check.assertEqual(state.revision, 2 if channel == 30 else 1)
        check.assertIsNone(state.character.staged)
        check.assertEqual(state.character.sheet, pc.staged)
        check.assertEqual(state.character.hp, 14 if channel == 30 else 16)
        detached = Detached(state)
        check.assertEqual(detached.character(), state.character)
        detached.spend_gold(1)
        check.assertEqual((await store.read(actor, scope)).character.sheet.coinpurse.gp, gold)
        phase = Phase(action_id="associate:100000000000000777", phase_id="associate")
        entry = await store.recorded(actor, scope, phase)
        check.assertEqual((entry.committed_revision, entry.rolls, entry.costs), (1, (), ()))
        row = await bot.mdb.dm_outbox.find_one({**scope.query(), **phase.query()})
        check.assertEqual(row["status"], "delivered" if channel == 30 else "uncertain")
        check.assertEqual(await bot.mdb.dm_action_journal.count_documents(scope.query()), state.revision)
    for collection in (bot.mdb.characters, bot.mdb.combats):
        check.assertEqual(await collection.count_documents({}), 0)
    print("PASS T02/G01/O01:", stage, "private dm association, isolated PCs, no refresh or native writes")


async def snapshot(bot):
    return {name: await bot.mdb[name].find().sort("_id").to_list(None) for name in (*INDEXES, "characters", "combats")}


async def interpretation(bot, stage):
    """Exercise the registered callback against real grants and populated records."""
    cog = bot.get_cog("ManagedCommands")

    before = await snapshot(bot)
    action = "How many arrows do I have?"
    valid = '{"kind":"inspect_inventory","item":"arrows"}'
    provider = SimpleNamespace(complete=AsyncMock(return_value=valid))
    cog.service.provider = provider
    try:
        await command(cog, HOST, DENIAL, action)
        provider.complete.assert_not_awaited()
        for actor in (PLAYER, OTHER, PEER):
            await command(cog, actor, PREVIEWS[Inventory], action, fail=True)
            await command(cog, actor, PREVIEWS[Inventory], action)
        check.assertEqual(provider.complete.await_count, 6)
        check.assertEqual(len({call.args[0] for call in provider.complete.await_args_list}), 1)
        for failure in (
            RuntimeError("synthetic"),
            asyncio.TimeoutError(),
            '{"kind":"setup"}',
            '{"kind":"inspect_inventory","item":"arrows","revision":0}',
            "invalid",
        ):
            provider.complete.side_effect = [failure, failure]
            await command(cog, OTHER, UNSUPPORTED, action)
            check.assertEqual(await snapshot(bot), before)
    finally:
        cog.service.provider = None
    print("PASS T07/T11:", stage, "scoped dm, provider failures and private replay left all records unchanged")


async def validation(bot, store, stage):
    from ai_dm.intent import Explore
    from ai_dm.planning import Frame, Planner
    from ai_dm.rules import Definition, Manifest, Source, Subject

    cog = bot.get_cog("ManagedCommands")
    frames = []
    actors = []
    for channel, dc in ((30, 11), (31, 16)):
        actor = Actor(PLAYER.guild_id, channel, PLAYER.user_id)
        actors.append(actor)
        scope = Scope(guild_id=actor.guild_id, channel_id=channel, campaign_id=f"local-{channel}")
        state = await store.read(actor, scope)
        pin = RULES if channel == 30 else Rules(edition="2024", release_id="synthetic-v2")
        check.assertEqual(state.rules, pin)
        source = Source(rules=pin, source_id="fixture", origin="synthetic", locators=("row-1",))
        definition = Definition(
            rules=pin,
            definition_id="search",
            version=pin.release_id,
            source_id="fixture",
            locator="row-1",
            layer="general",
            target="bookshelf",
            timing="action",
            max_distance=5,
            interrupts=(),
            resolution=dict(kind="check", skill="perception", dc=dict(value=dc, origin="authored", record_id="scene")),
        )
        manifest = Manifest(scope=scope, rules=pin, sources=(source,), definitions=(definition,))
        frames.append(
            Frame(
                manifest=manifest,
                revision=state.revision,
                character_id="same",
                owner_id=actor.user_id,
                subjects=(
                    Subject(
                        target="bookshelf",
                        instance_id="shelf",
                        eligible=True,
                        visible=True,
                        distance=3,
                        discretionary_allowed=False,
                    ),
                ),
                can_act=True,
                turn="outside_combat",
                action_available=True,
                interrupts=(),
            )
        )

    before = await snapshot(bot)
    intent = Explore(kind="explore", target="bookshelf")
    action = "Search the bookshelf"
    provider = SimpleNamespace(complete=AsyncMock(return_value=intent.json()))
    cog.service.provider = provider
    try:
        cog.service.planner = Planner(store, (frames[0],))
        await command(cog, actors[1], BLOCKED, action, interaction_id=91)
        cog.service.planner = Planner(store, tuple(frames))
        for actor, dc in zip(actors, (11, 16)):
            grant = await cog.service.dispatch(actor, "dm")
            plan = await cog.service.planner.preview(actor, grant, intent, 91)
            check.assertEqual((plan.scope.channel_id, plan.definition.resolution.dc.value), (actor.channel_id, dc))
            await command(cog, actor, VALIDATED, action, interaction_id=91)
            await command(cog, actor, DENIAL, action)  # Already journaled association interaction.
        check.assertEqual(len({call.args[0] for call in provider.complete.await_args_list}), 1)
        check.assertEqual(await snapshot(bot), before)
    finally:
        cog.service.planner = None
        cog.service.provider = None
    print("PASS T07/T10/S06:", stage, "same PC in two channels, distinct pins and DCs, read-only dm callback")


async def verify(bot, stage):
    verify_managed_registration(bot)
    store = await bind_store(bot)
    db = bot.mdb
    before = {name: await db[name].index_information() for name in INDEXES}
    await migrate(db)
    for name, indexes in INDEXES.items():
        check.assertEqual(await db[name].index_information(), before[name])
        check.assertEqual(len(before[name]), 1 + len(indexes))
    check.assertEqual(await db.dm_schema.count_documents({"_id": "managed", "version": 1}), 1)
    print("PASS T06/O03: repeatable schema and indexes")
    verify_stage = {"before": before_restart, "after": after_restart}[stage]
    await verify_stage(bot, store)
    await association(bot, store, stage)
    await interpretation(bot, stage)
    await validation(bot, store, stage)


def run(stage):
    from dbot import bot

    try:
        bot.loop.run_until_complete(verify(bot, stage))
    finally:
        bot.loop.run_until_complete(bot.close())


if __name__ == "__main__":
    configure()
    run(sys.argv[1])
