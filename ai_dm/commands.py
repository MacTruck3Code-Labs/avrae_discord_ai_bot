"""Discord transport and private setup menu. No game-state mutation."""

import asyncio
import time
from dataclasses import replace
from typing import Awaitable, Callable
from weakref import WeakValueDictionary

import disnake
from disnake.ext import commands

from ai_dm import map_delivery, world
from ai_dm.catalog import Lookup, Reference, lookup_request
from ai_dm.coordinator import ActionCoordinator, Response
from ai_dm.database.models import Delivery
from ai_dm.gameplay import GameplayResult, GameplayService, Replies
from ai_dm.integrations.provider import Provider
from ai_dm.intent import (
    Clarify,
    CombatAction,
    Drill,
    EndTurn,
    Explore,
    Inventory,
    Invocation,
    Move,
    Stance,
    interpret,
    local_combat,
    local_exploration,
    local_inventory,
    local_move,
    local_stance,
    local_turn,
)
from ai_dm.narration import Fact, Narration
from ai_dm.party_map import Snapshot
from ai_dm.permissions import Actor, Denied, DenyAll, Grant, authorize
from ai_dm.private import DENIAL, defer_component, private_reply
from ai_dm.setup_views import open_setup
from ai_dm.refresh import Review
from ai_dm.reactions import Ticket
from ai_dm.planning import Block, Plan, Planner


DM_PENDING = "Campaign authorization verified. Gameplay is not available yet."
UNSUPPORTED_EFFECT = "That attack, spell or effect isn't supported here. Nothing was spent."
UNSUPPORTED = "I couldn't interpret that safely. No action was taken."
PREVIEWS = {
    Inventory: "I understood an inventory query. Inventory lookup is not available yet.",
    Explore: "I understood an exploration request. No check was made.",
    EndTurn: "I understood an end-turn request. The turn has not changed.",
}
VALIDATED = "I checked the rules. No dice were rolled or state changed."
BLOCKED = "I can't validate that action safely. No action was taken."
GEOMETRY = "Where are you relative to the target?"
QUESTIONS = {"item": "Which item do you mean?", "target": "What do you want to examine?"}
ASSOCIATED = "Your local character is now associated with this campaign."
ALREADY_ASSOCIATED = "Your character is already associated. No changes were made."
SETUP_PENDING = "Campaign setup is not available yet. No content was imported."


class MapRequest:
    """An exact local read, separate from all spending intents."""


class CommandService:
    def __init__(
        self,
        authority,
        associations=None,
        provider: Provider | None = None,
        planner: Planner | None = None,
        inventory_count: Callable[[Actor, Grant, str], Awaitable[int]] | None = None,
        gameplay: GameplayService | None = None,
        configuration=None,
        lookup_rules=None,
        coordinator: ActionCoordinator | None = None,
    ):
        self.coordinator = coordinator
        self.lookup_rules = lookup_rules
        self.configuration = configuration
        self.gameplay = gameplay
        self.inventory_count = inventory_count
        self.planner = planner
        self.provider = provider
        self.authority = authority
        self.associations = associations

    async def dispatch(self, actor, operation):
        return await authorize(self.authority, actor, operation)

    def combat_request(self, action: str):
        if self.gameplay is not None and self.planner is None:
            return local_combat(action) or local_turn(action) or local_move(action) or local_stance(action)
        return None

    def coordinator_for(self, grant: Grant) -> ActionCoordinator | None:
        if self.coordinator is not None and self.coordinator.enabled_for(grant):
            return self.coordinator
        return None

    async def dm(self, actor, expected, action, interaction_id=None, *, admitted=False):
        grant = await authorize(self.authority, actor, "dm")
        if grant != expected or not isinstance(action, str) or not action.strip():
            raise Denied()
        if action.strip().casefold() in ("associate my character", "import my character"):
            if self.associations is None:
                raise Denied()
            delivery = await self.associations.associate(actor, grant, interaction_id)
            return delivery if delivery is not None else ALREADY_ASSOCIATED
        coordinator = self.coordinator_for(grant)
        try:
            request = lookup_request(action.strip())
        except Denied:
            if coordinator is None:
                raise
            request = None
        if request:
            return request
        phrase = action.strip().casefold().removesuffix(".")
        if phrase == "check my reaction" and self.gameplay:
            return await self.gameplay.decisions.check(actor, grant, interaction_id)
        if phrase == "show the battle map":
            return MapRequest() if self.gameplay else map_delivery.UNAVAILABLE
        if phrase in ("refresh my character", "update my character from d&d beyond", "check my refresh"):
            if self.associations is None:
                raise Denied()
            if phrase == "check my refresh":
                result = await self.associations.status(actor, grant)
            else:
                result = await self.associations.preview(actor, grant, interaction_id)
            if await authorize(self.authority, actor, "dm") != grant:
                raise Denied()
            return result
        adventure = world.parse(action)
        if adventure and (coordinator is None or adventure == "begin") and self.gameplay and not self.planner:
            return await self.gameplay.adventure(actor, grant, adventure, interaction_id)
        # Only complete deterministic commands bypass the exchange. A prefix match
        # (including an unsupported movement or cast) cannot consume ordinary language.
        if coordinator is not None and not admitted:
            exact_search = isinstance(local_exploration(action), Explore) and not action.strip().endswith("?")
            if exact_search:
                snapshot = await coordinator.store.read_context(actor, grant, interaction_id)
                exact_search = snapshot.visit is None
            if not exact_search and not local_inventory(action):
                return await coordinator.interpret(actor, grant, action, interaction_id)
        if coordinator is None and self.provider is None and self.gameplay is not None and self.planner is None:
            target = world.local_target(action)
            if target and not local_exploration(action):
                return await self.gameplay.adventure(actor, grant, "search", interaction_id, target=target)
        combat = self.combat_request(action)
        if combat is not None:
            if isinstance(combat, Clarify):
                return "Where do you want to aim?"
            if not isinstance(combat, (CombatAction, EndTurn, Drill, Move, Stance)):
                return UNSUPPORTED_EFFECT
            decision = await self.gameplay.execute(actor, grant, combat, interaction_id)
            if isinstance(decision, (Replies, Ticket)):
                return decision
            if await authorize(self.authority, actor, "dm") != grant:
                raise Denied()
            if decision is Block.GEOMETRY and isinstance(combat, Move):
                return "Can you clarify the route and have the encounter positions and terrain verified?"
            return {
                Block.TARGET: "Which target do you mean?",
                Block.GEOMETRY: GEOMETRY,
                Block.EFFECT: UNSUPPORTED_EFFECT,
                Block.RULE: UNSUPPORTED_EFFECT,
                Block.INTERRUPT: "This action needs an interruption check I can't resolve. Nothing was spent.",
            }.get(decision, BLOCKED)
        if self.provider is None:
            intent = local_inventory(action)
            if intent is None and self.gameplay is not None:
                intent = local_exploration(action)
            if intent is None or (isinstance(intent, Inventory) and self.inventory_count is None):
                return DM_PENDING
        else:
            result = await interpret(self.provider, grant, action.strip())
            if await authorize(self.authority, actor, "dm") != result.grant:
                raise Denied()
            intent = result.intent
        if isinstance(intent, Inventory) and self.inventory_count is not None:
            quantity = await self.inventory_count(actor, grant, intent.item)
            if await authorize(self.authority, actor, "dm") != grant:
                raise Denied()
            return f"{intent.item.capitalize()}: {quantity}"
        if isinstance(intent, Clarify):
            return QUESTIONS[intent.missing]
        if isinstance(intent, Explore) and (self.planner is not None or self.gameplay is not None):
            if self.planner is not None:
                decision = await self.planner.preview(actor, grant, intent, interaction_id)
            else:
                if local_exploration(action) != intent:
                    return UNSUPPORTED
                decision = await self.gameplay.execute(actor, grant, intent, interaction_id)
                if isinstance(decision, Replies):
                    return decision
            if await authorize(self.authority, actor, "dm") != grant:
                raise Denied()
            if decision is Block.DISCOVERED:
                return "You already discovered this."
            if decision is Block.RULE and self.planner is None:
                return "I need the scene and applicable rule confirmed before resolving that."
            if isinstance(decision, Plan):
                return VALIDATED
            if decision is Block.TARGET:
                return QUESTIONS["target"]
            if decision is Block.GEOMETRY:
                return GEOMETRY
            return BLOCKED
        return PREVIEWS.get(type(intent), UNSUPPORTED)

    async def setup(self, actor, expected):
        grant = await authorize(self.authority, actor, "setup")
        if grant != expected:
            raise Denied()
        if self.configuration is None:
            return SETUP_PENDING
        return await self.configuration.status(actor, grant)


def _format_references(rows: tuple[Reference, ...]) -> str:
    if not rows:
        return "No matching rule is available here."
    if len(rows) > 6:
        return "Please narrow the rule title or look up a rule by ID."
    if len(rows) > 1:
        return "Look up a rule by ID. " + ", ".join(f"{r.title} ({r.definition_id})" for r in rows)
    row = rows[0]
    text = (
        f"{row.title} ({row.layer}), {row.rules.edition}, release {row.rules.release_id}. "
        f"Rule {row.definition_id} version {row.version}. "
        f"Source {row.source_id} revision {row.source_revision}, page {row.page}."
    )
    return text + (f" Review status is {row.review}." if row.review else "")


async def _rule_reply(interaction, service, grant, number, request, *, review=False):
    try:
        rows = await service.lookup_rules(grant.actor, grant, request, review=review, interaction_id=number)
        text = _format_references(rows)
        if rows != await service.lookup_rules(
            grant.actor, grant, request, review=review, interaction_id=number
        ) or not map_delivery.routed(interaction, grant.actor, number):
            raise Denied()
    except Exception:
        text = DENIAL
    await private_reply(interaction, text, allowed_mentions=disnake.AllowedMentions.none())


async def public_reply(interaction, result: GameplayResult, service: GameplayService, *, submission=None) -> bool:
    """The first follow-up to an ephemeral defer can inherit its privacy. Use the bound channel explicitly."""
    scope = result.delivery.scope
    try:
        submission = interaction.id if submission is None else submission
        channel = interaction.channel
        actor = Actor.from_interaction(interaction)
        if (
            not isinstance(result.message, Narration)
            or not result.delivery.public_result
            or result.delivery.status != "sending"
            or result.delivery.phase.action_id
            not in (f"combat:{submission}", f"explore:{submission}", f"world:{submission}")
            or result.delivery.phase.phase_id != "party"
            or channel.id != scope.channel_id
            or channel.guild.id != scope.guild_id
            or actor != Actor(scope.guild_id, scope.channel_id, result.delivery.actor_id)
        ):
            return False
        content = result.message.render()
        number = interaction.id
        snapshot, options = None, {}
        if result.message.fact is Fact.MOVE:
            try:
                grant, snapshot = await service.movement_map(actor, result.delivery)
                if snapshot:
                    options = await map_delivery.attachment(snapshot.view)
            except Exception:
                snapshot = None
        await service.validate_public_dispatch(actor, result)
        if snapshot:
            try:
                current = await service.map_snapshot(actor, grant, movement=result.delivery)
            except Exception:
                current = None
            if snapshot != current:
                # The map may have lost just one token, or the whole party outcome may now be private.
                options = {}
                await service.validate_public_dispatch(actor, result)
            elif not options:
                content += " " + snapshot.view.description()
        if not map_delivery.routed(interaction, actor, number) or interaction.channel is not channel:
            return False
        await channel.send(content, allowed_mentions=disnake.AllowedMentions.none(), **options)
    except Exception:
        return False
    return True


async def gameplay_reply(interaction, service, actor, grant, number, message: Replies, submission):
    claimed = False
    for public in (False, True):
        if public and message.party is None:
            continue
        try:
            result = await service.claim(actor, grant, message, public=public)
            if not map_delivery.routed(interaction, actor, number):
                return
        except Exception:
            # A spent or interrupted claim cannot suppress the other destination.
            continue
        claimed = True
        if public:
            sent = await public_reply(interaction, result, service, submission=submission)
        else:
            sent = await private_reply(interaction, result.message)
        try:
            await service.finish(actor, result.delivery, sent)
        except Exception:
            # Leave this destination in sending for reconciliation. Never retry the send.
            pass
    if not claimed:
        await private_reply(interaction, DENIAL)


class ActionView(disnake.ui.View):
    """Private consent for one server-prepared attempt, keyed by the original slash interaction."""

    def __init__(self, service, candidate):
        super().__init__(timeout=120)
        self.deadline = time.monotonic() + 120
        self.service = service
        self.candidate = candidate

    async def _choose(self, button, interaction, *, confirm):
        candidate = self.candidate
        grant = candidate.grant
        try:
            actor = grant.actor
            number = interaction.id
            if (
                self.is_finished()
                or time.monotonic() >= self.deadline
                or interaction.data.custom_id != button.custom_id
                or not map_delivery.routed(interaction, actor, number)
            ):
                raise Denied()
            self.stop()
            await defer_component(interaction)
            if (
                await self.service.dispatch(actor, "dm") != grant
                or time.monotonic() >= self.deadline
                or not map_delivery.routed(interaction, actor, number)
            ):
                raise Denied()
            if not confirm:
                return await private_reply(interaction, "Action cancelled.")
            result = await self.service.gameplay.confirm(actor, grant, candidate, number, self.deadline)
            if not map_delivery.routed(interaction, actor, number):
                raise Denied()
            if isinstance(result, Ticket):
                return await decision_reply(interaction, self.service, actor, number, result)
            if isinstance(result, Replies):
                return await gameplay_reply(
                    interaction, self.service.gameplay, actor, grant, number, result, candidate.interaction_id
                )
        except Exception:
            pass
        await private_reply(interaction, DENIAL)

    @disnake.ui.button(label="Confirm action", style=disnake.ButtonStyle.primary)
    async def confirm(self, button, interaction):
        await self._choose(button, interaction, confirm=True)

    @disnake.ui.button(label="Cancel")
    async def cancel(self, button, interaction):
        await self._choose(button, interaction, confirm=False)


class DecisionView(disnake.ui.View):
    """Private, single-use, actor-bound controls. Reopen through the slash command after restart."""

    def __init__(self, service, grant, ticket):
        super().__init__(timeout=120)
        self.deadline = time.monotonic() + 120
        for choice in ticket.choices:
            button = disnake.ui.Button(label=choice.title())

            async def clicked(interaction, button=button, choice=choice):
                try:
                    actor = Actor.from_interaction(interaction)
                    number = interaction.id
                    if (
                        actor != grant.actor
                        or self.is_finished()
                        or interaction.data.custom_id != button.custom_id
                        or time.monotonic() >= self.deadline
                        or not map_delivery.routed(interaction, actor, number)
                    ):
                        raise Denied()
                    self.stop()
                    await defer_component(interaction)
                    operation = "setup" if ticket.operator else "dm"
                    if (
                        await service.dispatch(actor, operation) != grant
                        or time.monotonic() >= self.deadline
                        or not map_delivery.routed(interaction, actor, number)
                    ):
                        raise Denied()
                    result = await service.gameplay.decisions.check(
                        actor, grant, number, operator=ticket.operator, ticket=ticket, choice=choice
                    )
                except Exception:
                    await private_reply(interaction, DENIAL)
                    return
                await decision_reply(interaction, service, actor, number, result)

            button.callback = clicked
            self.add_item(button)


CONTENT_LIMIT = 2000


def _pages(parts):
    """Pack whole, server-rendered sentences or roll results. Never split a map legend."""
    pages = []
    page = ""
    for part in parts:
        if not part or len(part) > CONTENT_LIMIT:
            raise Denied()
        if page and len(page) + 1 + len(part) > CONTENT_LIMIT:
            pages.append(page)
            page = ""
        page = f"{page} {part}" if page else part
    if page:
        pages.append(page)
    return pages


def _private_pages(ticket: Ticket):
    message = ticket.message
    if len(message) <= CONTENT_LIMIT:
        return [message]
    # Controls stay on the short first send even if a later history page fails.
    return _pages([ticket.summary]) + _pages(ticket.history)


def _party_pages(message, view):
    sentences = message.split(". ")
    parts = [s + "." for s in sentences[:-1]] + [sentences[-1]]
    if view:
        parts.append(view.description())
    return _pages(parts)


async def decision_reply(interaction, service, actor, number, ticket):
    decisions = service.gameplay.decisions
    delivered = False
    try:
        for index, page in enumerate(_private_pages(ticket)):
            grant = await decisions.dispatch(actor, ticket)
            if not map_delivery.routed(interaction, actor, number):
                raise Denied()
            options = {"view": DecisionView(service, grant, ticket)} if not index and ticket.choices else {}
            if not await private_reply(interaction, page, **options):
                return
            delivered = True
    except Exception:
        if not delivered:
            await private_reply(interaction, DENIAL)
        return
    delivery = None
    sent = False
    try:
        delivery = await decisions.dispatch(actor, ticket, public=True, claim=True)
        if delivery:
            options = {}
            view = await decisions.dispatch(actor, ticket, public=True, board=True) if ticket.movement else None
            if view:
                options = await map_delivery.attachment(view)
            message = await decisions.dispatch(actor, ticket, public=True)
            if not message:
                raise Denied()
            pages = _party_pages(message, view)
            for index, page in enumerate(pages):
                if index and await decisions.dispatch(actor, ticket, public=True) != message:
                    raise Denied()
                if not map_delivery.routed(interaction, actor, number):
                    raise Denied()
                files = options if index == len(pages) - 1 else {}
                await interaction.channel.send(page, allowed_mentions=disnake.AllowedMentions.none(), **files)
            sent = True
    except Exception:
        pass
    if delivery:
        try:
            await decisions.finish(delivery, sent)
        except Exception:
            pass  # Never automatically resend an ambiguous claim.


class RefreshView(disnake.ui.View):
    """One private review. Disnake generates a random custom ID per button and view."""

    def __init__(self, service, grant: Grant, review: Review):
        super().__init__(timeout=120)
        self.service = service
        self.grant = grant
        self.review = review
        self.deadline = time.monotonic() + 120

    async def reserve(self, button, interaction):
        actor = Actor.from_interaction(interaction)
        if (
            actor != self.grant.actor
            or interaction.data.custom_id != button.custom_id
            or self.is_finished()
            or time.monotonic() >= self.deadline
        ):
            raise Denied()
        self.stop()
        await defer_component(interaction)
        if await self.service.dispatch(actor, "dm") != self.grant or time.monotonic() >= self.deadline:
            raise Denied()
        return actor

    @disnake.ui.button(label="Confirm refresh", style=disnake.ButtonStyle.primary)
    async def confirm(self, button, interaction):
        try:
            actor = await self.reserve(button, interaction)
            delivery = await self.service.associations.confirm(actor, self.grant, interaction.id, self.review)
        except Exception:
            await private_reply(interaction, DENIAL)
            return
        version = self.review.after.sheet.beyond.version
        sent = await private_reply(
            interaction, f"Applied character v{version}. Damage and spent resources carried over."
        )
        try:
            await self.service.associations.finish(actor, delivery, sent)
        except Exception:
            pass  # Ambiguous acknowledgement stays in sending for private reconciliation.

    @disnake.ui.button(label="Cancel")
    async def cancel(self, button, interaction):
        try:
            await self.reserve(button, interaction)
        except Exception:
            await private_reply(interaction, DENIAL)
            return
        await private_reply(interaction, "Review cancelled. Nothing applied.")

    async def on_error(self, error, item, interaction):
        await private_reply(interaction, DENIAL)


async def private_review(interaction, service, grant, review):
    old, new = review.before.sheet.beyond, review.after.sheet.beyond
    playable = ", ".join(new.playable) or "none"
    text = (
        f"Private D&D Beyond update • {review.after.sheet.name} • v{old.version} → v{new.version}\n"
        f"Approved for play under existing rules • {playable}\n"
        f"Edition {new.rules.edition} • {new.rules.release_id} • Level cap {review.level_cap}\n"
        "Other spells, attacks, actions and host-verified feats/features are reference only. "
        "Native scripts, balances and rest resets are ignored. Unchanged fields omitted.\n"
        + "\n".join(review.diff)
        + "\nApply these changes? This review expires in two minutes."
    )
    # No confirmation control until all preceding pages were sent privately.
    try:
        while text:
            if await service.dispatch(Actor.from_interaction(interaction), "dm") != grant:
                raise Denied()
            end = len(text) if len(text) <= 1900 else text.rfind("\n", 0, 1900)
            if end <= 0:
                raise Denied()
            page, text = text[:end], text[end:].lstrip("\n")
            options = {} if text else {"view": RefreshView(service, grant, review)}
            if not await private_reply(interaction, page, allowed_mentions=disnake.AllowedMentions.none(), **options):
                return
    except Exception:
        await private_reply(interaction, DENIAL)


class ManagedCommands(commands.Cog):
    def __init__(self, bot, authority=None):
        self.bot = bot
        self.service = CommandService(authority if authority is not None else DenyAll())
        self._admissions = WeakValueDictionary()

    async def _submission(self, interaction, action: str) -> tuple[Actor, Grant, int | None, bool]:
        # Start the private acknowledgement immediately. Never hold a lock or a transaction over Discord I/O.
        ack = asyncio.create_task(interaction.response.defer(ephemeral=True))
        try:
            actor = Actor.from_interaction(interaction)
            number = getattr(interaction, "id", None)
            admitted = False
            request = self.service.combat_request(action)
            if isinstance(request, (CombatAction, EndTurn, Drill, Move, Stance)):
                # A later signal/end cannot overtake an earlier callback's initial authority read.
                key = actor.guild_id, actor.channel_id
                async with self._admissions.setdefault(key, asyncio.Lock()):
                    grant = await self.service.dispatch(actor, "dm")
                    coordinator = self.service.coordinator_for(grant)
                    if (
                        not coordinator
                        or not isinstance(request, Invocation)
                        or await coordinator.matches_import(actor, grant, number, request)
                    ):
                        await self.service.gameplay.reserve_combat(actor, grant, request, number)
                        admitted = True
            else:
                grant = await self.service.dispatch(actor, "dm")
        finally:
            await ack
        if Actor.from_interaction(interaction) != actor or getattr(interaction, "id", None) != number:
            raise Denied()
        return actor, grant, number, admitted

    @commands.slash_command(name="avrae-dm", description="Describe your character's action", dm_permission=False)
    async def dm(self, interaction: disnake.ApplicationCommandInteraction, action: str):
        try:
            actor, grant, number, admitted = await self._submission(interaction, action)
            message = await self.service.dm(actor, grant, action, number, admitted=admitted)
            if Actor.from_interaction(interaction) != actor or getattr(interaction, "id", None) != number:
                raise Denied()
        except Exception:
            message = DENIAL
        if isinstance(message, Ticket):
            return await decision_reply(interaction, self.service, actor, number, message)
        if isinstance(message, Lookup):
            return await _rule_reply(interaction, self.service, grant, number, message)
        if isinstance(message, MapRequest):
            return await map_delivery.requested(interaction, actor, grant, number, self.service.gameplay)
        if isinstance(message, Review):
            return await private_review(interaction, self.service, grant, message)
        if isinstance(message, Response):
            try:
                if await self.service.dispatch(actor, "dm") != grant or message.recheck is None:
                    raise Denied()
                await message.recheck()
                if not map_delivery.routed(interaction, actor, number):
                    raise Denied()
                view = ActionView(self.service, message.review) if message.review else None
                options = {"view": view} if view else {}
                sent = await private_reply(
                    interaction, message.text, allowed_mentions=disnake.AllowedMentions.none(), **options
                )
                if view and not sent:
                    view.stop()
            except Exception:
                await private_reply(interaction, DENIAL)
            return
        if isinstance(message, Replies):
            return await gameplay_reply(interaction, self.service.gameplay, actor, grant, number, message, number)
        if isinstance(message, Delivery):
            sent = await private_reply(interaction, ASSOCIATED)
            try:
                await self.service.associations.finish(actor, message, sent)
            except Exception:
                pass
            if self.service.gameplay is not None:
                await map_delivery.standalone(
                    interaction,
                    actor,
                    replace(grant, revision=grant.revision + 1),
                    number,
                    self.service.gameplay,
                    opening=message,
                )
            return
        await private_reply(interaction, message)

    @commands.Cog.listener()
    async def on_party_terrain_commit(self, interaction, grant: Grant, previous: Snapshot):
        """Internal post-commit notification from a trusted world writer, never a player command."""
        if self.service.gameplay is not None:
            await map_delivery.standalone(
                interaction, grant.actor, grant, interaction.id, self.service.gameplay, previous=previous
            )

    @commands.slash_command(name="avrae-setup", description="Open the private campaign setup menu", dm_permission=False)
    async def setup_campaign(
        self,
        interaction: disnake.ApplicationCommandInteraction,
        instruction: str = None,
        attachment: disnake.Attachment = None,
    ):
        try:
            actor = Actor.from_interaction(interaction)
            number = getattr(interaction, "id", None)
            await interaction.response.defer(ephemeral=True)
            if Actor.from_interaction(interaction) != actor or getattr(interaction, "id", None) != number:
                raise Denied()
            grant = await self.service.dispatch(actor, "setup")
            if not map_delivery.routed(interaction, actor, number):
                raise Denied()
            if (
                self.service.gameplay
                and attachment is None
                and instruction
                and instruction.strip().casefold() == "skip pending reaction"
            ):
                ticket = await self.service.gameplay.decisions.check(actor, grant, number, operator=True)
                return await decision_reply(interaction, self.service, actor, number, ticket)
            if instruction and attachment is None:
                request = lookup_request(instruction.strip())
                if request:
                    return await _rule_reply(interaction, self.service, grant, number, request, review=True)
            await open_setup(interaction, self.service, grant, number, instruction, attachment)
        except Exception:
            await private_reply(interaction, DENIAL)


def setup(bot):
    bot.add_cog(ManagedCommands(bot))


def verify_managed_registration(bot):
    """Fail headless startup if a legacy command or extra cog is registered."""
    if set(bot.cogs) != {"ManagedCommands"} or bot.commands or bot.user_commands or bot.message_commands:
        raise RuntimeError("Unexpected managed-mode command surface")
    if {cmd.name for cmd in bot.slash_commands} != {"avrae-dm", "avrae-setup"}:
        raise RuntimeError("Unexpected managed-mode slash command surface")
    if any(cmd.children for cmd in bot.slash_commands):
        raise RuntimeError("Unexpected managed-mode subcommands")
