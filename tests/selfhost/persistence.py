"""T04/T06 on the disposable authenticated M1 replica set only. Run on both sides of a bot restart."""

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from ai_dm.commands import DENIAL, DM_PENDING, verify_managed_registration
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


async def command(cog, actor, expected):
    interaction = SimpleNamespace(
        guild_id=actor.guild_id,
        channel_id=actor.channel_id,
        author=SimpleNamespace(id=actor.user_id),
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    await cog.dm.callback(cog, interaction, "synthetic")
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


def run(stage):
    from dbot import bot

    try:
        bot.loop.run_until_complete(verify(bot, stage))
    finally:
        bot.loop.run_until_complete(bot.close())


if __name__ == "__main__":
    configure()
    run(sys.argv[1])
