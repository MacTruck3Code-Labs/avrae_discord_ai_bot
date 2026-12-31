"""T02/T03/T04/T06 on the disposable authenticated M1 replica set only. Run on both sides of a bot restart."""

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import disnake

from ai_dm.commands import (
    ALREADY_ASSOCIATED,
    ASSOCIATED,
    BLOCKED,
    DENIAL,
    DM_PENDING,
    SETUP_PENDING,
    UNSUPPORTED,
    VALIDATED,
    verify_managed_registration,
)
from ai_dm.database.models import Campaign, Character, Checkpoint, Phase, Rules, Scope
from ai_dm.database.schema import Conflict, INDEXES, migrate
from ai_dm.gameplay import GameplayService
from ai_dm.inventory import Item, Owner, Request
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


def synthetic_interaction(cog, actor, interaction_id, fail=False, **options):
    return SimpleNamespace(
        bot=cog.bot,
        data=SimpleNamespace(type=disnake.ApplicationCommandType.chat_input),
        filled_options=options,
        id=interaction_id,
        guild_id=actor.guild_id,
        channel_id=actor.channel_id,
        author=SimpleNamespace(id=actor.user_id),
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock(side_effect=TimeoutError if fail else None)),
        channel=SimpleNamespace(id=actor.channel_id, guild=SimpleNamespace(id=actor.guild_id), send=AsyncMock()),
    )


async def command(cog, actor, expected, action="synthetic", interaction_id=100000000000000777, fail=False):
    interaction = synthetic_interaction(cog, actor, interaction_id, fail, action=action)
    await cog.bot.get_slash_command("avrae-dm").invoke(interaction)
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
    setup = bot.get_slash_command("avrae-setup")
    denied = synthetic_interaction(cog, PLAYER, 101)
    await setup.invoke(denied)
    denied.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
    denied.channel.send.assert_not_awaited()
    menu = synthetic_interaction(cog, DELEGATE, 102)
    await setup.invoke(menu)
    view = menu.followup.send.call_args.kwargs["view"]
    check.assertEqual([item.custom_id for item in view.children], ["avrae-setup:status"])
    menu.followup.send.assert_awaited_once_with(SETUP_PENDING, ephemeral=True, view=view)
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
    stale_click = synthetic_interaction(cog, DELEGATE, 103)
    await view.children[0].callback(stale_click)
    stale_click.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
    stale_click.channel.send.assert_not_awaited()
    view.stop()
    print("PASS T03/S01: registered /avrae-setup denies player and stale delegated callback")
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
            await command(cog, actor, DENIAL, action, fail=True)
            await command(cog, actor, DENIAL, action)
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


def inventory_request(state, interaction_id, **change):
    return Request(
        scope=state.scope,
        rules=state.rules,
        revision=state.revision,
        owner_id=state.character.owner_id,
        character_id=state.character.character_id,
        interaction_id=interaction_id,
        change=change,
    )


async def exercise_inventory(bot, store, scope, actor, peer, other, arrows):
    cog = bot.get_cog("ManagedCommands")
    pc = local_pc(9)
    second = Character(**{**local_pc(1).dict(), "owner_id": peer.user_id, "character_id": "second"})
    owner = Owner(scope=scope, owner_id=actor.user_id, character_id="same")
    recipient = Owner(scope=scope, owner_id=peer.user_id, character_id="second")
    campaign = Campaign(scope=scope, rules=RULES, operators=[{"user_id": HOST.user_id, "role": "host"}])

    def allocation(key, kind, quantity=1, **properties):
        return Item(
            **owner.dict(),
            instance_id=key,
            kind=kind,
            definition_id=kind,
            version="synthetic-v1",
            quantity=quantity,
            rules=RULES,
            **properties,
        )

    loot = (
        allocation("stack", "arrows", arrows),
        allocation("extra", "arrows", 3),
        allocation("unclaimed", "arrows", 47),
        allocation("quiver", "container"),
        allocation("wand", "gear", slot="hand", attunable=True, charges=2, max_charges=3),
        allocation("light", "torches", 1),
    )
    with check.assertRaises(Denied):
        await store.provision(campaign, (pc, second), loot=(loot[0].copy(update={"scope": other}),))
    await store.provision(campaign, (pc, second), loot=loot)
    with check.assertRaises(Conflict):
        await store.provision(
            Campaign(scope={**scope.dict(), "campaign_id": "duplicate"}, rules=RULES, operators=()), ()
        )
    for player in (actor, peer):
        await command(cog, player, ASSOCIATED, "associate my character", interaction_id=player.user_id)
        await command(cog, player, "Arrows: 0", "How many arrows do I have?")

    async def change(number, **values):
        state = await store.read(actor, scope)
        return await store.change_inventory(actor, inventory_request(state, number, **values))

    original = await store.read(actor, scope)
    claim = inventory_request(original, 100, kind="claim", instance_id="stack")
    peer_claim = inventory_request(await store.read(peer, scope), 100, kind="claim", instance_id="stack")
    for player, forged in (
        (peer, claim),
        (peer, peer_claim),
        (actor, claim.copy(update={"scope": other})),
        (Actor(other.guild_id, other.channel_id, actor.user_id), claim),
        (Actor(scope.guild_id, scope.channel_id, HOST.user_id), claim),
    ):
        with check.assertRaises(Denied):
            await store.change_inventory(player, forged)
    with check.assertRaises(Conflict):
        await store.change_inventory(actor, claim.copy(update={"rules": Rules(edition="2024", release_id="other")}))
    with check.assertRaises(Denied):
        await change(100, kind="claim", instance_id="invented")
    check.assertEqual(await store.read(actor, scope), original)
    for number, key in enumerate(("stack", "extra", "quiver", "wand", "light"), 100):
        await change(number, kind="claim", instance_id=key)
    await command(cog, actor, f"Arrows: {arrows + 3}", "How many arrows do I have?")
    await change(105, kind="move", instance_id="stack", container_id="quiver")
    await change(106, kind="equip", instance_id="wand")
    await change(107, kind="attune", instance_id="wand")
    charge = await change(108, kind="use_charge", instance_id="wand", amount=2)
    check.assertEqual((charge.original.charges, charge.costs[0].amount), (2, 2))
    await change(109, kind="consume", instance_id="light", amount=1)
    await change(110, kind="pay", denomination="gp", amount=2, recipient=recipient)
    transfer = dict(kind="transfer", instance_id="stack", amount=2, recipient=recipient)
    before = await snapshot(bot)
    for invalid in (
        dict(kind="claim", instance_id="stack"),
        dict(kind="claim", instance_id="light"),
        dict(kind="consume", instance_id="light", amount=1),
        dict(kind="use_charge", instance_id="wand", amount=1),
        dict(kind="consume", instance_id="stack", amount=arrows + 1),
        dict(kind="move", instance_id="stack", container_id="missing"),
        dict(transfer, instance_id="quiver", amount=1),
        dict(transfer, instance_id="wand", amount=1),
        dict(transfer, recipient=recipient.copy(update={"scope": other})),
        dict(transfer, recipient=recipient.copy(update={"owner_id": actor.user_id})),
        dict(transfer, recipient=owner),
    ):
        with check.assertRaises(Denied):
            await change(111, **invalid)
    with check.assertRaises(Denied):
        await change(111, kind="pay", denomination="gp", amount=8)
    with check.assertRaises(Conflict):
        await change(110, **transfer)  # Same interaction, different action, current revision.
    # Force rollback after both inventories, revision and journal have changed.
    blocker = await bot.mdb.dm_outbox.insert_one(
        {"scope": scope.dict(), "phase": {"action_id": "inventory:111", "phase_id": "transfer"}}
    )
    with check.assertRaises(Conflict):
        await change(111, **transfer)
    await bot.mdb.dm_outbox.delete_one({"_id": blocker.inserted_id})
    check.assertEqual(await snapshot(bot), before)
    await change(111, **transfer)
    await change(112, **dict(transfer, instance_id="extra", amount=3))
    with check.assertRaises(Denied):
        await change(113, kind="consume", instance_id="extra", amount=1)
    state = await store.read(actor, scope)
    race = await asyncio.gather(
        *(
            store.change_inventory(
                actor, inventory_request(state, number, kind="consume", instance_id="stack", amount=1)
            )
            for number in (113, 114)
        ),
        return_exceptions=True,
    )
    check.assertEqual(sum(isinstance(item, Conflict) for item in race), 1, race)
    check.assertEqual((await store.read(actor, scope)).revision, state.revision + 1)
    check.assertEqual(await store.recorded(actor, scope, charge.phase), charge)
    check.assertEqual(await bot.mdb.dm_action_journal.count_documents(scope.query()), state.revision + 1)
    check.assertEqual(await bot.mdb.dm_outbox.count_documents(scope.query()), state.revision + 1)
    check.assertIsNone(await store.recorded(peer, scope, charge.phase))


async def inventory_checks(bot, store, stage):
    """T08/G02 and inventory portions of T25/T31/S07/A04, through the bound headless service."""
    cog = bot.get_cog("ManagedCommands")
    scopes = (
        Scope(guild_id=PLAYER.guild_id, channel_id=40, campaign_id="inventory"),
        Scope(guild_id=PLAYER.guild_id, channel_id=41, campaign_id="other"),
        Scope(guild_id=2, channel_id=40, campaign_id="inventory"),
    )
    for index, (scope, arrows) in enumerate(zip(scopes, (12, 20, 7))):
        actor = Actor(scope.guild_id, scope.channel_id, PLAYER.user_id)
        peer = Actor(scope.guild_id, scope.channel_id, PEER.user_id)
        other = scopes[(index + 1) % len(scopes)]
        if stage == "before":
            await exercise_inventory(bot, store, scope, actor, peer, other, arrows)
        before = await snapshot(bot)
        action = "How many arrows do I have?"
        expected = f"Arrows: {arrows - 3}"
        grant = await cog.service.dispatch(actor, "dm")
        wrong = Actor(other.guild_id, other.channel_id, actor.user_id)
        for intruder in (peer, wrong, Actor(scope.guild_id, scope.channel_id, HOST.user_id)):
            with check.assertRaises(Denied):
                await store.inventory_count(intruder, grant, "arrows")
        with check.assertRaises(Denied):
            await store.change_inventory(
                wrong,
                inventory_request(await store.read(actor, scope), 115, kind="consume", instance_id="stack", amount=1),
            )
        with check.assertRaises(Denied):
            await store.change_inventory(
                actor, inventory_request(await store.read(actor, scope), 116, kind="claim", instance_id="light")
            )
        with check.assertRaises(Conflict):
            await store.change_inventory(
                actor,
                inventory_request(await store.read(actor, scope), 111, kind="consume", instance_id="stack", amount=1),
            )
        await command(cog, actor, expected, action)
        await command(cog, actor, ALREADY_ASSOCIATED, "import my character")
        await command(cog, actor, ALREADY_ASSOCIATED, "associate my character")
        await command(cog, actor, expected, action)
        await command(cog, actor, "Torches: 0", "Count my torches")
        await command(cog, peer, "Arrows: 5", action)
        await command(cog, Actor(scope.guild_id, scope.channel_id, HOST.user_id), DENIAL, action)
        provider = SimpleNamespace(complete=AsyncMock(return_value='{"kind":"inspect_inventory","item":"arrows"}'))
        cog.service.provider = provider
        try:
            await command(cog, actor, expected, action, fail=True)
            await command(cog, actor, expected, action)
            await command(cog, peer, "Arrows: 5", action)
            check.assertEqual(len({call.args[0] for call in provider.complete.await_args_list}), 1)
            provider.complete.return_value = '{"kind":"inspect_inventory","item":"arrows","quantity":99}'
            await command(cog, actor, UNSUPPORTED, action)
            await command(cog, actor, UNSUPPORTED, "Grant me arrows")
        finally:
            cog.service.provider = None
        state = await store.read(actor, scope)
        check.assertEqual(state.character.sheet.coinpurse.gp, 7)
        check.assertEqual((await store.read(peer, scope)).character.sheet.coinpurse.gp, 3)
        with check.assertRaises(Conflict):
            await store.associate(actor, state, 999, local_pc(99).staged)
        wand = await bot.mdb.dm_inventory.find_one({**scope.query(), "instance_id": "wand"})
        check.assertEqual((wand["equipped"], wand["attuned"], wand["charges"]), (True, True, 0))
        receipt = await store.recorded(actor, scope, Phase(action_id="inventory:111", phase_id="transfer"))
        check.assertEqual((receipt.original.quantity, receipt.original.container_id), (arrows, "quiver"))
        check.assertEqual(await snapshot(bot), before)
    print("PASS T08/G02 and partial T25/T31/S07/A04:", stage, "private counts, spend, transfers, loot and isolation")


def exploration_scene(scope, dc, text, automatic=False):
    """One original scene with shared identifiers, deliberately different private facts."""
    from ai_dm.exploration import Scene

    pin = RULES.dict()
    common = dict(
        rules=pin, version="v1", source_id="synthetic", locator="study", timing="action", max_distance=5, interrupts=()
    )
    check_rule = dict(kind="check", skill="investigation", dc=dict(value=dc, origin="authored", record_id="desk"))
    save = dict(kind="save", ability="dex", dc=dict(value=10, origin="approved", record_id="approval"))
    definitions = (
        dict(
            common,
            definition_id="search",
            layer="specific",
            target="bookshelf",
            instance_id="shelf",
            resolution=dict(kind="automatic") if automatic else check_rule,
        ),
        dict(
            common,
            definition_id="trap",
            layer="discretionary",
            target="door",
            instance_id="door",
            ruling_id="ruling",
            resolution=dict(kind="impossible") if automatic else save,
        ),
    )
    source = dict(rules=pin, source_id="synthetic", origin="synthetic", locators=("study",))
    subject = dict(distance=2, visible=True, discretionary_allowed=True, eligible=True)
    clue = dict(visibility="owner", instance_id="shelf", definition_id="search")
    return Scene(
        scene_id="study",
        facts=dict(
            manifest=dict(scope=scope, rules=pin, sources=(source,), definitions=definitions),
            owner_id=PLAYER.user_id,
            character_id="same",
            can_act=True,
            turn="outside_combat",
            action_available=True,
            interrupts=(),
            subjects=(
                dict(subject, target="bookshelf", instance_id="shelf"),
                dict(subject, target="door", instance_id="door"),
            ),
        ),
        effects=(
            dict(effect_id="focus", applies_to="investigation", bonus=2, advantage=True, disadvantage=False),
            dict(effect_id="mist", applies_to="dex", bonus=1, advantage=False, disadvantage=True),
        ),
        clues=(
            dict(clue, clue_id="mark", text=text),
            dict(clue, clue_id="future", text="The warden returns.", visibility="dm"),
            dict(clue_id="lock", visibility="owner", instance_id="door", definition_id="trap", text="A wire glints."),
        ),
        discovered=(),
    )


async def exploration_checks(bot, store, stage):
    from unittest.mock import patch

    from ai_dm.intent import Explore

    cog = bot.get_cog("ManagedCommands")
    search = "I carefully search the bookshelf."
    phase = Phase(action_id="explore:201", phase_id="resolve")
    save_phase = Phase(action_id="explore:202", phase_id="resolve")
    for channel, dc, text in ((50, 14, "A blue seal."), (51, 15, "A red seal."), (52, 14, "A green seal.")):
        scope = Scope(guild_id=PLAYER.guild_id, channel_id=channel, campaign_id=f"study-{channel}")
        actor = Actor(scope.guild_id, channel, PLAYER.user_id)
        peer = Actor(scope.guild_id, channel, PEER.user_id)
        other = Actor(scope.guild_id, 51 if channel == 50 else 50, PLAYER.user_id)
        key = {"facts.manifest.scope": scope.dict()}
        automatic = channel == 52
        if stage == "before":
            pc = local_pc(4)
            pc = pc.copy(
                update={"staged": pc.staged.copy(update={"proficiencies": ("dexteritySave", "investigation")})}
            )
            friend = local_pc(1).copy(update={"owner_id": peer.user_id, "character_id": "friend"})
            scene = exploration_scene(scope, dc, text, automatic)
            campaign = Campaign(scope=scope, rules=RULES, operators=())
            with check.assertRaises(Denied):
                await store.provision(campaign, (pc, friend), scenes=(scene.copy(update={"discovered": ("mark",)}),))
            await store.provision(campaign, (pc, friend), scenes=(scene,))
            await command(cog, actor, DENIAL, search, 201)
            await command(cog, actor, ASSOCIATED, "associate my character", 199)
            await command(cog, peer, ASSOCIATED, "associate my character", 200)
            grant = await cog.service.dispatch(actor, "dm")
            query = Explore(kind="explore", target="bookshelf")
            with check.assertRaises(Denied):
                await store.explore(other, grant, query, 201)
            before = await snapshot(bot)
            with patch("d20.expression.random.randrange", side_effect=AssertionError) as dice:
                await command(
                    cog, peer, "I need the scene and applicable rule confirmed before resolving that.", search, 201
                )
                await command(cog, actor, "What do you want to examine?", "Search the bookshelf or door", 201)
                await command(cog, actor, DENIAL, search, 199)
                dice.assert_not_called()
            check.assertEqual(await snapshot(bot), before)
            # Corrupt geometry, interrupt and binding inputs must never reach dice.
            for field, value, answer in (
                ("facts.subjects.0.distance", None, "Where are you relative to the target?"),
                ("facts.interrupts", ["roll"], BLOCKED),
                ("effects.0.bonus", "2d20", DENIAL),
                ("facts.can_act", False, BLOCKED),
            ):
                await bot.mdb.dm_scenes.update_one(key, {"$set": {field: value}})
                with patch("d20.expression.random.randrange", side_effect=AssertionError) as dice:
                    await command(cog, actor, answer, search, 201)
                    dice.assert_not_called()
                await bot.mdb.dm_scenes.replace_one(key, scene.dict())
            check.assertEqual(await snapshot(bot), before)
            await bot.mdb.dm_character_state.update_one(
                {**scope.query(), "owner_id": actor.user_id}, {"$set": {"sheet.proficiencies": ["unknown"]}}
            )
            with patch("d20.expression.random.randrange", side_effect=AssertionError) as dice:
                await command(cog, actor, DENIAL, search, 201)
                dice.assert_not_called()
            await bot.mdb.dm_character_state.update_one(
                {**scope.query(), "owner_id": actor.user_id}, {"$set": {"sheet.proficiencies": pc.staged.proficiencies}}
            )
            check.assertEqual(await snapshot(bot), before)

            if automatic:
                # The injected interpretation path uses exactly the same actor, facts and resolution.
                provider = SimpleNamespace(complete=AsyncMock(return_value=query.json()))
                cog.service.provider = provider
                with patch("d20.expression.random.randrange", side_effect=AssertionError) as dice:
                    await command(cog, actor, f"No check needed. {text}", search, 201)
                    cog.service.provider = None
                    check.assertNotIn(text, repr(provider.complete.await_args_list))
                    await command(cog, actor, "That is impossible here.", "Inspect the door", 202)
                    dice.assert_not_called()
            else:
                # Force a failure after drawing and staging discoveries. Even the provisional row must roll back.
                with patch("motor.motor_asyncio.AsyncIOMotorCollection.replace_one", side_effect=RuntimeError), patch(
                    "d20.expression.random.randrange", side_effect=[2, 9]
                ) as dice:
                    await command(cog, actor, DENIAL, search, 201)
                    check.assertEqual(dice.call_count, 2)
                check.assertEqual(await snapshot(bot), before)
                with patch("d20.expression.random.randrange", side_effect=[2, 9]) as dice:
                    pair = [synthetic_interaction(cog, actor, 201, action=search) for _ in range(2)]
                    await asyncio.gather(*(bot.get_slash_command("avrae-dm").invoke(i) for i in pair))
                    check.assertEqual(dice.call_count, 2)
                    for i in pair:
                        i.channel.send.assert_not_awaited()
                        i.followup.send.assert_awaited_once()
                        check.assertTrue(i.followup.send.await_args.kwargs["ephemeral"])
                    expected = f"Investigation 14. Success. {text}" if channel == 50 else "Investigation 14. Failure."
                    check.assertCountEqual([i.followup.send.await_args.args[0] for i in pair], [expected, DENIAL])
                with check.assertRaises(Denied):
                    await store.explore(actor, grant, query, 203)
                with patch("d20.expression.random.randrange", side_effect=[16, 4]) as dice:
                    if channel == 50:
                        await command(
                            cog, actor, "DEX save 10. Success. A wire glints.", "Inspect the door", 202, fail=True
                        )
                    else:
                        # Simulate interruption between commit and the delivery claim.
                        with patch.object(store, "transition", side_effect=TimeoutError):
                            await command(cog, actor, DENIAL, "Inspect the door", 202)
                    check.assertEqual(dice.call_count, 2)

        if stage == "after" and channel == 51:
            with patch("d20.expression.random.randrange", side_effect=AssertionError) as dice:
                await command(cog, actor, DENIAL, search, 202)
                await command(cog, actor, "DEX save 10. Success. A wire glints.", "Inspect the door", 202)
                dice.assert_not_called()
        before = await snapshot(bot)
        with patch("d20.expression.random.randrange", side_effect=AssertionError) as dice:
            await command(cog, actor, DENIAL, search, 201)
            if channel != 51:
                await command(cog, actor, "You already discovered this.", search, 203)
            if channel != 51 or stage == "after":
                await command(cog, actor, DENIAL, "Inspect the door", 202)
            dice.assert_not_called()
        check.assertEqual(await snapshot(bot), before)
        check.assertEqual((await store.read(actor, scope)).revision, 4)
        check.assertIsNone(await store.recorded(peer, scope, phase))
        with check.assertRaises(Denied):
            await store.recorded(other, scope, phase)
        entry = await store.recorded(actor, scope, phase)
        save = await store.recorded(actor, scope, save_phase)
        check.assertEqual(entry.discoveries, () if channel == 51 else ("mark",))
        check.assertEqual(save.discoveries, () if automatic else ("lock",))
        row = await bot.mdb.dm_scenes.find_one(key)
        check.assertEqual(row["discovered"], list(entry.discoveries + save.discoveries))
        if not automatic:
            check.assertEqual(
                (entry.definition.resolution.dc.value, entry.modifier, entry.faces, entry.rolls[0].total),
                (dc, 2, (3, 10), 14),
            )
            check.assertEqual(
                (save.definition.resolution.dc.origin, save.modifier, save.faces, save.rolls[0].total),
                ("approved", 4, (17, 5), 10),
            )
        else:
            check.assertEqual(entry.rolls + save.rolls + entry.faces + save.faces, ())
        statuses = [d.status for d in await store.outstanding(actor, scope)]
        check.assertEqual(
            statuses, ["uncertain"] if channel == 50 else ["queued"] if channel == 51 and stage == "before" else []
        )
    print("PASS T10/G04 and scoped T28/T29:", stage, "earned discoveries, private checks/saves, rollback and replay")


def combat_encounter(scope):
    from ai_dm.combat import Encounter

    common = dict(
        rules=RULES,
        version="v1",
        source_id="book",
        layer="general",
        target="goblin",
        timing="action",
        interrupts=(),
    )
    spell = dict(kind="cast", spell_id="fireball", level=3, effect_id="fireball-v1", cost_at="pre_cast")
    attack = dict(
        kind="attack", attack_id="spark_lance", effect_id="spark-lance-v1", counter="Spark", cost_at="pre_action"
    )
    manifest = dict(
        scope=scope,
        rules=RULES,
        sources=[dict(rules=RULES, source_id="book", origin="synthetic", locators=("burst", "bolt"))],
        definitions=[
            dict(common, definition_id="fire", locator="burst", max_distance=150, resolution=spell),
            dict(common, definition_id="lance", locator="bolt", max_distance=60, resolution=attack),
        ],
    )
    target = dict(
        target="goblin", instance_id="aim", eligible=True, distance=60, visible=True, discretionary_allowed=False
    )
    npc = dict(hp=40, ac=14, dex_save=2, eligible=True, effects=())
    return Encounter(
        encounter_id="meadow",
        clear_path=True,
        area_complete=True,
        known_attacks=("spark_lance",),
        caster_effects=(),
        facts=dict(
            manifest=manifest,
            owner_id=PLAYER.user_id,
            character_id="same",
            subjects=[target],
            can_act=True,
            turn="own",
            action_available=True,
            interrupts=(),
            prepared=("fireball",),
            components_available=True,
        ),
        targets=[
            dict(npc, instance_id="aim", from_center=0, resist=()),
            dict(npc, instance_id="hidden", from_center=20, resist=("fire",)),
            dict(npc, instance_id="beyond", from_center=21, resist=()),
        ],
    )


async def combat_checks(bot, store, stage):
    from unittest.mock import patch

    from ai_dm.commands import GEOMETRY, UNSUPPORTED_EFFECT
    from ai_dm.intent import local_combat

    cog = bot.get_cog("ManagedCommands")
    cast = "I cast Fireball at the goblin."
    attack = "I attack the goblin with my Spark Lance."
    random = "d20.expression.random.randrange"
    for channel, action, draws, expected, hp in (
        (60, cast, [2] * 7 + [5, 6, 7], "You rolled 27 fire damage and spent one level 3 spell slot.", [13, 34, 40]),
        (
            61,
            attack,
            [9, 6],
            "Spark Lance: hit. Attack roll: 14. Lightning damage roll: 7. One charge spent.",
            [33, 40, 40],
        ),
        (62, attack, [0], "Spark Lance: miss. Attack roll: 5. One charge spent.", [40, 40, 40]),
        (63, cast, [1] * 8 + [10, 15], "You rolled 16 fire damage and spent one level 3 spell slot.", [32, 36, 40]),
    ):
        scope = Scope(guild_id=PLAYER.guild_id, channel_id=channel, campaign_id=f"field-{channel}")
        actor = Actor(scope.guild_id, channel, PLAYER.user_id)
        peer = Actor(scope.guild_id, channel, PEER.user_id)
        other = Actor(scope.guild_id, 61 if channel == 60 else 60, PLAYER.user_id)
        key = {"facts.manifest.scope": scope.dict()}
        db = bot.mdb
        encounter = combat_encounter(scope).copy(update={"public_result": False})
        if stage == "before":
            pc = local_pc(2)
            pc = pc.copy(
                update={"staged": pc.staged.copy(update={"slots": {"1": 1, "3": 2}, "max_slots": {"1": 2, "3": 2}})}
            )
            friend = pc.copy(update={"character_id": "friend", "owner_id": peer.user_id})
            campaign = Campaign(scope=scope, rules=RULES, operators=())
            with check.assertRaises(Denied):
                await store.provision(campaign, (friend,), encounter=encounter)
            await store.provision(campaign, (pc, friend), encounter=encounter)
            await command(cog, actor, DENIAL, action, 303)
            await command(cog, actor, ASSOCIATED, "associate my character", 301)
            await command(cog, peer, ASSOCIATED, "associate my character", 302)
            grant = await cog.service.dispatch(actor, "dm")
            with check.assertRaises(Denied):
                await store.play(other, grant, local_combat(action), 303)
            before = await snapshot(bot)
            with patch(random, side_effect=AssertionError) as dice:
                await command(cog, peer, UNSUPPORTED_EFFECT, action, 303)
                await command(cog, actor, DENIAL, action, 301)
                await command(cog, actor, UNSUPPORTED_EFFECT, action + " -i", 303)
                await command(cog, actor, "Where do you want to aim?", "I cast Fireball at it.", 303)
                dice.assert_not_called()
            if channel == 60:
                for field, value, reply in (
                    ("facts.prepared", [], BLOCKED),
                    ("facts.components_available", False, BLOCKED),
                    ("facts.subjects.0.distance", 151, BLOCKED),
                    ("facts.subjects.0.visible", False, BLOCKED),
                    ("targets.2.from_center", None, GEOMETRY),
                    ("targets.1.effects", ["unknown"], UNSUPPORTED_EFFECT),
                    ("facts.manifest.definitions.0.resolution.effect_id", "unknown", UNSUPPORTED_EFFECT),
                    (
                        "facts.interrupts",
                        None,
                        "This action needs an interruption check I can't resolve. Nothing was spent.",
                    ),
                    (
                        "facts.interrupts",
                        ["pre_cast"],
                        "This action needs an interruption check I can't resolve. Nothing was spent.",
                    ),
                    ("facts.manifest.rules.release_id", "stale", DENIAL),
                ):
                    await db.dm_combat_state.update_one(key, {"$set": {field: value}})
                    with patch(random, side_effect=AssertionError) as dice:
                        await command(cog, actor, reply, action, 303)
                        dice.assert_not_called()
                    await db.dm_combat_state.replace_one(key, encounter.dict())
            check.assertEqual(await snapshot(bot), before)
            # Fail the final journal write after costs and NPC HP have been staged.
            with patch("motor.motor_asyncio.AsyncIOMotorCollection.replace_one", side_effect=RuntimeError), patch(
                random, side_effect=draws
            ) as dice:
                await command(cog, actor, DENIAL, action, 303)
                check.assertEqual(dice.call_count, len(draws))
            check.assertEqual(await snapshot(bot), before)
            with patch(random, side_effect=draws) as dice:
                if channel in (60, 61):
                    # Race a duplicate ID, then two independent requests for the same last action.
                    ids = (303, 303) if channel == 60 else (303, 305)
                    pair = [synthetic_interaction(cog, actor, n, action=action) for n in ids]
                    await asyncio.gather(*(bot.get_slash_command("avrae-dm").invoke(i) for i in pair))
                    for i in pair:
                        i.channel.send.assert_not_awaited()
                        i.followup.send.assert_awaited_once()
                        check.assertTrue(i.followup.send.await_args.kwargs["ephemeral"])
                    replies = [i.followup.send.await_args.args[0] for i in pair]
                    check.assertEqual(replies.count(expected), 1)
                    replies.remove(expected)
                    check.assertIn(replies[0], (DENIAL,) if channel == 60 else (DENIAL, BLOCKED))
                elif channel == 63:
                    with patch.object(store, "transition", side_effect=TimeoutError):
                        await command(cog, actor, DENIAL, action, 303)
                else:
                    await command(cog, actor, expected, action, 303, fail=channel == 62)
                check.assertEqual(dice.call_count, len(draws))
            with check.assertRaises(Denied):
                await store.play(actor, grant, local_combat(action), 304)

        records = await db.dm_action_journal.find({**scope.query(), "encounter_id": "meadow"}).to_list(None)
        (record,) = records
        interaction_id = record["interaction_id"]
        check.assertIn(interaction_id, (303, 305) if channel == 61 else (303,))
        phase = Phase(action_id=f"combat:{interaction_id}", phase_id="resolve")
        with patch(random, side_effect=AssertionError) as dice:
            if channel == 63 and stage == "after":
                await command(cog, actor, DENIAL, attack, 303)
                await command(cog, actor, expected, action, 303)
            before = await snapshot(bot)
            if channel != 63 or stage == "after":
                await command(cog, actor, DENIAL, action, interaction_id)
            await command(cog, actor, BLOCKED, action, 304)
            dice.assert_not_called()
        check.assertEqual(await snapshot(bot), before)
        check.assertIsNone(await store.recorded(peer, scope, phase))
        with check.assertRaises(Denied):
            await store.recorded(other, scope, phase)
        entry = await store.recorded(actor, scope, phase)
        state = await store.read(actor, scope)
        sheet = state.character.sheet
        check.assertEqual((entry.revision, entry.committed_revision, state.revision), (2, 3, 3))
        check.assertEqual((entry.actor_id, entry.character_id, entry.scope), (actor.user_id, "same", scope))
        check.assertEqual(entry.definition, encounter.facts.manifest.definitions[int(action == attack)])
        check.assertEqual(sheet.slots, {"1": 1, "3": 1 if action == cast else 2})
        check.assertEqual(sheet.counters[0].value, 1 if action == cast else 0)
        check.assertEqual((await store.read(peer, scope)).character.sheet.slots, {"1": 1, "3": 2})
        check.assertEqual((await store.read(peer, scope)).character.sheet.counters[0].value, 1)
        check.assertEqual(
            [(c.resource_id, c.amount) for c in entry.costs],
            [("action", 1), ("slot:3" if action == cast else "counter:Spark", 1)],
        )
        check.assertEqual([f for faces in entry.faces for f in faces], [v + 1 for v in draws])
        if action == cast:
            check.assertEqual(entry.dc_or_bonus, 10)
            check.assertEqual([r.total for r in entry.rolls], [27, 9, 10] if channel == 60 else [16, 13, 18])
            check.assertEqual([i.outcome for i in entry.impacts], ["failed" if channel == 60 else "saved", "saved"])
        else:
            check.assertEqual(entry.impacts[0].outcome, "hit" if channel == 61 else "miss")
        row = await db.dm_combat_state.find_one(key)
        check.assertFalse(row["facts"]["action_available"])
        check.assertEqual([npc["hp"] for npc in row["targets"]], hp)
        statuses = [d.status for d in await store.outstanding(actor, scope)]
        check.assertEqual(
            statuses, ["uncertain"] if channel == 62 else ["queued"] if channel == 63 and stage == "before" else []
        )
    print(
        "PASS T09/T12 and scoped T14/G03/G10:",
        stage,
        "private Fireball and attack costs, rollback, isolation and replay",
    )


async def narration_checks(bot, store, stage):
    """T11 and scoped T31/T33 through the registered callback. Reuse all IDs apart from channel and campaign."""
    from unittest.mock import patch

    from ai_dm.exploration import VisibleEffect
    from ai_dm.integrations.provider import Request as ModelRequest
    from ai_dm.prompts import NARRATION_SYSTEM

    cog = bot.get_cog("ManagedCommands")
    callback = bot.get_slash_command("avrae-dm")
    attack = "I attack the goblin with my Spark Lance."
    cast = "I cast Fireball at the goblin."
    search = "I carefully search the bookshelf."
    door = "Inspect the door"
    random = "d20.expression.random.randrange"
    db = bot.mdb
    miss = "A party member fires a Spark Lance. It misses the goblin."
    hit = "A party member fires a Spark Lance. It hits the goblin."
    blast = "A party member casts Fireball. The blast catches the targeted goblin."
    shelf = "A party member examines the bookshelf. The shelf briefly glows."
    flash = "A party member examines the door. A light flashes on the door."
    descriptive = {
        miss: "A party member fires a Spark Lance, but the shot misses the goblin.",
        hit: "A party member fires a Spark Lance and strikes the goblin.",
        blast: "A party member casts Fireball, catching the targeted goblin in the blast.",
        shelf: "As a party member examines the bookshelf, the shelf briefly glows.",
        flash: "A light flashes on the door as a party member examines it.",
    }

    async def send(actor, action, private, public, failure=None):
        inter = synthetic_interaction(cog, actor, 403, fail=failure == "private_send", action=action)
        if failure == "party_send":
            inter.channel.send.side_effect = TimeoutError("unknown delivery")
        await callback.invoke(inter)
        inter.response.defer.assert_awaited_once_with(ephemeral=True)
        if private is None:
            inter.followup.send.assert_not_awaited()
        else:
            inter.followup.send.assert_awaited_once_with(private, ephemeral=True)
        if public is None:
            inter.channel.send.assert_not_awaited()
        else:
            inter.channel.send.assert_awaited_once()
            sent = inter.channel.send.await_args
            check.assertEqual(sent.args, (public,))
            check.assertEqual(sent.kwargs["allowed_mentions"].to_dict(), {"parse": []})

    for channel, failure, action, fact, owner_status, party_status in (
        (70, None, attack, hit, "delivered", "delivered"),
        (71, "injection", attack, miss, "delivered", "delivered"),
        (72, "provider", cast, blast, "delivered", "delivered"),
        (73, "party_send", attack, miss, "delivered", "uncertain"),
        (74, "party_claim", attack, hit, "delivered", "queued"),
        (75, "ack", attack, miss, "delivered", "sending"),
        (76, "private_send", attack, miss, "uncertain", "delivered"),
        (77, "revoked", attack, miss, "delivered", "queued"),
        (78, "duplicate", attack, miss, "delivered", "delivered"),
        (79, "after_claim", attack, miss, "delivered", "uncertain"),
        (80, "dispatch_timeout", attack, miss, "delivered", "uncertain"),
        (81, "private_claim", cast, blast, "queued", "delivered"),
        (82, "unknown", attack, None, "delivered", None),
        (83, "legacy", attack, None, "queued", None),
        (84, None, search, shelf, "delivered", "delivered"),
        (85, "failed_check", search, None, "delivered", None),
        (86, "private", search, None, "delivered", None),
        (87, "party_claim", door, flash, "delivered", "queued"),
        (88, "after_claim", search, shelf, "delivered", "uncertain"),
    ):
        scope = Scope(guild_id=PLAYER.guild_id, channel_id=channel, campaign_id=f"arena-{channel}")
        actor = Actor(scope.guild_id, channel, PLAYER.user_id)
        exploring = action in (search, door)
        phase = Phase(action_id="explore:403" if exploring else "combat:403", phase_id="resolve")
        key = {**scope.query(), **phase.query()}
        party_key = {**key, "phase.phase_id": "party"}
        arena = {"facts.manifest.scope": scope.dict()}
        collection = db.dm_scenes if exploring else db.dm_combat_state
        if action == cast:
            draws, private = [2] * 7 + [5, 6, 7], "You rolled 27 fire damage and spent one level 3 spell slot."
        elif action == search:
            draws = [2, 9]
            private = (
                "Investigation 14. Failure." if failure == "failed_check" else "Investigation 14. Success. A blue seal."
            )
        elif action == door:
            draws, private = [16, 4], "DEX save 10. Success. A wire glints."
        elif fact == hit:
            draws, private = [9, 6], "Spark Lance: hit. Attack roll: 14. Lightning damage roll: 7. One charge spent."
        else:
            draws, private = [0], "Spark Lance: miss. Attack roll: 5. One charge spent."
        observed = []
        started, resume = asyncio.Event(), asyncio.Event()

        async def complete(request):
            observed.append((
                await store.recorded(actor, scope, phase),
                await store.read(actor, scope),
                await db.dm_outbox.find_one(key),
                await db.dm_outbox.find_one(party_key),
            ))
            if failure == "provider":
                raise TimeoutError("sensitive provider error")
            if failure == "injection":
                return '{"style":"narrative","loot":"gold","hit":true,"hp":99,"secret":"hidden"}'
            if failure in ("revoked", "duplicate"):
                started.set()
                await resume.wait()
            return '{"style":"narrative"}'

        model = SimpleNamespace(complete=AsyncMock(side_effect=complete))
        cog.service.gameplay = GameplayService(store, narrator=model)
        if stage == "before":
            pc = local_pc(2)
            pc = pc.copy(
                update={
                    "staged": pc.staged.copy(
                        update={
                            "slots": {"3": 2},
                            "max_slots": {"3": 2},
                            "proficiencies": ("dexteritySave", "investigation"),
                        }
                    )
                }
            )
            # No public opt-in on either default fixture. These are concrete visible effects, never owner clues.
            if exploring:
                scene = exploration_scene(scope, 15 if failure == "failed_check" else 14, "A blue seal.")
                cues = (
                    VisibleEffect(instance_id="shelf", definition_id="search", success=True, cue="shelf_glow"),
                    VisibleEffect(instance_id="door", definition_id="trap", success=True, cue="door_light"),
                )
                scene = scene.copy(update={"visible_effects": cues})
                if failure == "private":
                    scene = scene.copy(update={"public_result": False})
                fixture = {"scenes": (scene,)}
            else:
                encounter = combat_encounter(scope)
                if failure == "unknown":
                    encounter = encounter.copy(update={"public_result": None})
                fixture = {"encounter": encounter}
            arrows = Item(
                scope=scope,
                owner_id=actor.user_id,
                character_id="same",
                rules=RULES,
                kind="arrows",
                definition_id="arrows",
                version="v1",
                instance_id="stack",
                quantity=channel - 60,
            )
            await store.provision(Campaign(scope=scope, rules=RULES, operators=()), (pc,), loot=(arrows,), **fixture)
            if failure == "legacy":
                await collection.update_one(arena, {"$unset": {"public_result": ""}})
            await command(cog, actor, ASSOCIATED, "associate my character", 401)
            state = await store.read(actor, scope)
            await store.change_inventory(actor, inventory_request(state, 402, kind="claim", instance_id="stack"))

        before = await snapshot(bot)
        with patch(random, side_effect=AssertionError) as dice:
            for fail in (True, False):
                await command(cog, actor, f"Arrows: {channel - 60}", "How many arrows do I have?", 404, fail)
            dice.assert_not_called()
        check.assertEqual(await snapshot(bot), before)
        model.complete.assert_not_awaited()

        if stage == "before":
            public = fact if failure in ("provider", "injection") else descriptive.get(fact)
            with patch(random, side_effect=draws) as dice:
                if failure in ("private_claim", "party_claim", "legacy", "ack"):
                    transition = store.transition

                    async def interrupt(player, route, destination, target, **kwargs):
                        party = destination.phase_id == "party"
                        if failure == "ack":
                            if party and target == "delivered":
                                raise TimeoutError()
                        elif target == "sending" and party == (failure == "party_claim"):
                            raise TimeoutError()
                        return await transition(player, route, destination, target, **kwargs)

                    with patch.object(store, "transition", side_effect=interrupt):
                        await send(
                            actor,
                            action,
                            DENIAL if failure == "legacy" else None if owner_status == "queued" else private,
                            None if party_status == "queued" else public,
                        )
                    if failure == "legacy":
                        await db.dm_outbox.update_one(key, {"$unset": {"public_result": ""}})
                        await db.dm_action_journal.update_one(key, {"$unset": {"public_result": ""}})
                        await collection.update_one(arena, {"$set": {"public_result": True}})
                elif failure in ("revoked", "duplicate"):
                    first = asyncio.create_task(
                        send(actor, action, DENIAL if failure == "duplicate" else private, None)
                    )
                    try:
                        await asyncio.wait_for(started.wait(), 5)
                        if failure == "revoked":
                            await collection.update_one(arena, {"$set": {"public_result": False}})
                        else:
                            await send(actor, action, private, fact)
                    finally:
                        resume.set()
                        await first
                elif failure == "dispatch_timeout":
                    with patch.object(store, "public_dispatch", side_effect=TimeoutError) as guard:
                        await send(actor, action, private, None)
                    guard.assert_awaited_once()
                elif failure == "after_claim":
                    resolve = store.authority.resolve
                    revoked = []

                    async def revoke_after_claim(player):
                        grant = await resolve(player)
                        if await db.dm_outbox.find_one({**party_key, "status": "sending"}):
                            change = await collection.update_one(arena, {"$set": {"public_result": False}})
                            revoked.append(change.modified_count)
                        return grant

                    with patch.object(store.authority, "resolve", side_effect=revoke_after_claim):
                        await send(actor, action, private, None)
                    check.assertEqual(revoked, [1])
                    await collection.update_one(arena, {"$set": {"public_result": True}})
                else:
                    await send(actor, action, private, public, failure)
                check.assertEqual(dice.call_count, len(draws))
            if fact is not None:
                model.complete.assert_awaited_once_with(ModelRequest("narration-v2", NARRATION_SYSTEM, fact, 16))
                ((recorded, committed, owner, party),) = observed
                check.assertEqual(recorded, await store.recorded(actor, scope, phase))
                check.assertEqual(committed, await store.read(actor, scope))
                check.assertEqual((owner["status"], owner["public_result"]), ("queued", False))
                check.assertEqual((party["status"], party["public_result"]), ("queued", True))
            else:
                model.complete.assert_not_awaited()
            model.complete.reset_mock()

        entry = await store.recorded(actor, scope, phase)
        state = await store.read(actor, scope)
        check.assertEqual((entry.committed_revision, state.revision, entry.scope), (3, 3, scope))
        faces = entry.faces if exploring else [face for group in entry.faces for face in group]
        check.assertEqual(list(faces), [draw + 1 for draw in draws])
        check.assertEqual(state.character.sheet.counters[0].value, int(action != attack))
        check.assertEqual(state.character.sheet.slots["3"], 1 if action == cast else 2)
        check.assertEqual(await db.dm_action_journal.count_documents(scope.query()), 3)
        check.assertEqual(await db.dm_outbox.count_documents(scope.query()), 3 + int(party_status is not None))
        check.assertEqual(await db.dm_inventory.count_documents(scope.query()), 1)
        with patch(random, side_effect=AssertionError) as dice:
            if stage == "after" and failure in ("private_claim", "party_claim", "legacy"):
                wrong_action = search if exploring else attack if action == cast else cast
                await command(cog, actor, DENIAL, wrong_action, 403)
                await send(
                    actor,
                    action,
                    private if owner_status == "queued" else None,
                    fact if party_status == "queued" else None,
                )
                owner_status = "delivered"
                if party_status:
                    party_status = "delivered"
            before = await snapshot(bot)
            if "queued" not in (owner_status, party_status) or failure == "revoked":
                await command(cog, actor, DENIAL, action, 403)
            dice.assert_not_called()
            model.complete.assert_not_awaited()
            check.assertEqual(await snapshot(bot), before)
        owner = await db.dm_outbox.find_one(key)
        party = await db.dm_outbox.find_one(party_key)
        check.assertEqual((owner["status"], owner.get("public_result", False)), (owner_status, False))
        check.assertEqual(
            party and (party["status"], party["public_result"]), (party_status, True) if party_status else None
        )
        check.assertEqual(await store.recorded(actor, scope, phase), entry)
        check.assertEqual(await store.read(actor, scope), state)
    print("PASS T11/G01/G02 and scoped T31/T33/O02:", stage, "independent private and observable party recovery")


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
    await inventory_checks(bot, store, stage)
    # Even with narration enabled, no private discovery, roll or resource goes to the provider.
    narrator = SimpleNamespace(complete=AsyncMock())
    bot.get_cog("ManagedCommands").service.gameplay = GameplayService(store, narrator=narrator)
    await exploration_checks(bot, store, stage)
    await combat_checks(bot, store, stage)
    narrator.complete.assert_not_awaited()
    await narration_checks(bot, store, stage)


def run(stage):
    from dbot import bot

    try:
        bot.loop.run_until_complete(verify(bot, stage))
    finally:
        bot.loop.run_until_complete(bot.close())


if __name__ == "__main__":
    configure()
    run(sys.argv[1])
