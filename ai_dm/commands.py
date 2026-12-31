"""Discord transport and private setup menu. No game-state mutation."""

import time
from typing import Awaitable, Callable

import disnake
from disnake.ext import commands

from ai_dm.database.models import Delivery
from ai_dm.exploration import ExplorationService, PrivateResult
from ai_dm.integrations.provider import Provider
from ai_dm.intent import Clarify, EndTurn, Explore, Inventory, interpret, local_exploration, local_inventory
from ai_dm.permissions import Actor, Denied, DenyAll, Grant, authorize
from ai_dm.planning import Block, Plan, Planner


DENIAL = "This action is unavailable in your current campaign scope."
DM_PENDING = "Campaign authorization verified. Gameplay is not available yet."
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


class CommandService:
    def __init__(
        self,
        authority,
        associations=None,
        provider: Provider | None = None,
        planner: Planner | None = None,
        inventory_count: Callable[[Actor, Grant, str], Awaitable[int]] | None = None,
        exploration: ExplorationService | None = None,
    ):
        self.exploration = exploration
        self.inventory_count = inventory_count
        self.planner = planner
        self.provider = provider
        self.authority = authority
        self.associations = associations

    async def dispatch(self, actor, operation):
        return await authorize(self.authority, actor, operation)

    async def dm(self, actor, expected, action, interaction_id=None):
        grant = await authorize(self.authority, actor, "dm")
        if grant != expected or not isinstance(action, str) or not action.strip():
            raise Denied()
        if action.strip().casefold() in ("associate my character", "import my character"):
            if self.associations is None:
                raise Denied()
            delivery = await self.associations.associate(actor, grant, interaction_id)
            return delivery if delivery is not None else ALREADY_ASSOCIATED
        if self.provider is None:
            intent = local_inventory(action)
            if intent is None and self.exploration is not None:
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
        if isinstance(intent, Explore) and (self.planner is not None or self.exploration is not None):
            if self.planner is not None:
                decision = await self.planner.preview(actor, grant, intent, interaction_id)
            else:
                if local_exploration(action) != intent:
                    return UNSUPPORTED
                decision = await self.exploration.execute(actor, grant, intent, interaction_id)
                if isinstance(decision, PrivateResult):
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
        return SETUP_PENDING


async def private_reply(interaction, content, **kwargs):
    """Never use a channel send or public fallback, including after a failed defer."""
    try:
        if interaction.response.is_done():
            await interaction.followup.send(content, ephemeral=True, **kwargs)
        else:
            await interaction.response.send_message(content, ephemeral=True, **kwargs)
    except Exception:
        # No private data, content echo, exception text, or public retry.
        return False
    return True


async def defer_component(interaction):
    if not interaction.response.is_done():
        await interaction.response.defer(with_message=True, ephemeral=True)


class SetupView(disnake.ui.View):
    def __init__(self, service, grant):
        super().__init__(timeout=120)
        self.service = service
        self.grant = grant
        self.used = False
        self.deadline = time.monotonic() + 120

    def expired(self):
        return self.is_finished() or time.monotonic() >= self.deadline

    async def interaction_check(self, interaction):
        try:
            actor = Actor.from_interaction(interaction)
            if actor != self.grant.actor or self.used or self.expired():
                raise Denied()
            await defer_component(interaction)
            await self.service.setup(actor, self.grant)
            if self.used or self.expired():
                raise Denied()
            return True
        except Exception:
            await private_reply(interaction, DENIAL)
            return False

    @disnake.ui.button(label="Check setup status", custom_id="avrae-setup:status")
    async def status(self, button: disnake.ui.Button, interaction: disnake.MessageInteraction):
        try:
            actor = Actor.from_interaction(interaction)
            if actor != self.grant.actor or self.used or self.expired():
                raise Denied()
            # Reauthorize in the service and reserve locally before the await.
            self.used = True
            await defer_component(interaction)
            message = await self.service.setup(actor, self.grant)
            if self.expired():
                raise Denied()
            self.stop()
        except Exception:
            message = DENIAL
        await private_reply(interaction, message)

    async def on_error(self, error, item, interaction):
        await private_reply(interaction, DENIAL)


class ManagedCommands(commands.Cog):
    def __init__(self, bot, authority=None):
        self.bot = bot
        self.service = CommandService(authority if authority is not None else DenyAll())

    @commands.slash_command(name="avrae-dm", description="Describe your character's action", dm_permission=False)
    async def dm(self, interaction: disnake.ApplicationCommandInteraction, action: str):
        try:
            await interaction.response.defer(ephemeral=True)
            actor = Actor.from_interaction(interaction)
            grant = await self.service.dispatch(actor, "dm")
            message = await self.service.dm(actor, grant, action, getattr(interaction, "id", None))
        except Exception:
            message = DENIAL
        if isinstance(message, (Delivery, PrivateResult)):
            if isinstance(message, PrivateResult):
                service, delivery, content = self.service.exploration, message.delivery, message.message
            else:
                service, delivery, content = self.service.associations, message, ASSOCIATED
            sent = await private_reply(interaction, content)
            try:
                await service.finish(actor, delivery, sent)
            except Exception:
                # Interrupted acknowledgements remain in "sending" for reconciliation.
                pass
            return
        await private_reply(interaction, message)

    @commands.slash_command(name="avrae-setup", description="Open the private campaign setup menu", dm_permission=False)
    async def setup_campaign(
        self,
        interaction: disnake.ApplicationCommandInteraction,
        instruction: str = None,
        attachment: disnake.Attachment = None,
    ):
        try:
            await interaction.response.defer(ephemeral=True)
            actor = Actor.from_interaction(interaction)
            grant = await self.service.dispatch(actor, "setup")
            message = await self.service.setup(actor, grant)
            if instruction is not None or attachment is not None:
                # No ingestion/download or echo until the corresponding milestone.
                await private_reply(interaction, message)
                return
            await private_reply(interaction, message, view=SetupView(self.service, grant))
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
