"""One private action exchange. No model prose, durable decisions or writes."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Awaitable, Callable, Literal

from pydantic import constr

from ai_dm import gameplay_payloads as wire, mechanics, prompts
from ai_dm.combat import Encounter
from ai_dm.database.models import Scope
from ai_dm.gameplay_tools import Candidate, GameplayTools
from ai_dm.integrations.provider import Request, ToolProvider
from ai_dm.integrations.tool_calls import ToolCall, ToolLimits, ToolPayload, ToolResult, validate
from ai_dm.intent import Invocation
from ai_dm.permissions import Actor, Denied, Grant
from ai_dm.rules import Check, Save
from ai_dm.world_scene import RoomScene

if TYPE_CHECKING:
    from ai_dm.database.store import Store


CallId = constr(strict=True, regex=r"^[a-zA-Z0-9_-]{1,128}$")


class Read(ToolPayload):
    kind: Literal["read"]
    call_id: CallId
    count: Literal["arrows", "torches"] | None = None


class Select(wire.Proposal):
    kind: Literal["preview", "propose"]


class Clarification(ToolPayload):
    kind: Literal["clarify_item", "clarify_target", "clarify_action", "unsupported"]


class Decision(ToolPayload):
    choice: Read | Select | Clarification


@dataclass(frozen=True)
class Response:
    text: str
    review: Candidate | None = None
    recheck: Callable[[], Awaitable[None]] | None = None


QUESTIONS = {
    "clarify_item": "Which item do you mean?",
    "clarify_target": "Which target do you mean? Please distinguish it by a visible feature or position.",
    "clarify_action": "Are you asking for information or requesting an action? Please specify one.",
    "unsupported": "I can’t resolve that here. Please describe one supported action or ask for a preview.",
}
UNAVAILABLE = "I don’t have a verified answer here. Please narrow the question."


def _citation(row: wire.Citation, edition: str) -> str:
    return (
        f"{row.title} ({row.definition_id}, {row.version}) • {row.layer} rule • {edition} • "
        f"{row.source_id} {row.source_revision}, page {row.page}"
    )


def _subject(subject: wire.Subject) -> str:
    distance = "distance unknown" if subject.distance_ft is None else f"{subject.distance_ft} ft"
    return f"{subject.label} ({distance})"


def _render(data: wire.Result) -> str:
    """Only render fields from the owner's validated projection, never the assistant transcript."""
    if isinstance(data, wire.Spellbook):
        slots = [f"Level {s.level} slots {s.remaining}/{s.maximum}" for s in data.slots]
        spells = []
        for spell in data.entries:
            level = spell.level if spell.level is not None else "unknown"
            preparation = "prepared" if spell.prepared else "not prepared"
            spells.append(f"{spell.name} • level {level} • {preparation}")
        if data.status == "unavailable":
            spells.append("Spell names unavailable")
        lines = slots + spells
    elif data.status != "ok":
        return UNAVAILABLE
    elif isinstance(data, wire.Character):
        return f"{data.name} • HP {data.hp}/{data.max_hp} • temporary HP {data.temp_hp} • AC {data.ac}"
    elif isinstance(data, wire.Combat):
        if data.own_turn is None:
            return UNAVAILABLE
        round_label = f"Round {data.round_number}" if data.round_number is not None else "Round unknown"
        if not data.own_turn:
            return f"{round_label}. It isn’t your turn."
        status = {True: "available", False: "spent", None: "unknown"}
        movement = "unknown" if data.movement_ft is None else f"{data.movement_ft} ft remaining"
        return (
            f"{round_label}. Your turn. Action {status[data.action_remaining]}. "
            f"Bonus action {status[data.bonus_remaining]}. Movement {movement}."
        )
    elif isinstance(data, wire.Inventory):
        lines = []
        for item in data.entries:
            line = f"{item.kind.capitalize()} × {item.quantity}"
            if item.kind == "gear":
                equipment = "equipped" if item.equipped else "unequipped"
                line += f" • {equipment} • charges remaining {item.charges}"
            lines.append(line)
    elif isinstance(data, wire.Location):
        lines = [_subject(s) for s in data.entries]
    elif isinstance(data, wire.Context):
        lines = [_subject(data.subject), *(c.text for c in data.entries)]
        if data.citation:
            lines.append(_citation(data.citation, data.edition))
    elif isinstance(data, wire.Memory):
        return data.text or UNAVAILABLE
    elif isinstance(data, (wire.Positions, wire.Features)):
        lines = [f"{p.label} {p.cell}" for p in data.entries]
        if isinstance(data, wire.Features) and data.elapsed_minutes is not None:
            lines.insert(0, f"Elapsed time in minutes · {data.elapsed_minutes}")
            if data.door_open is not None:
                lines.append("The door is open." if data.door_open else "The door is closed.")
    elif isinstance(data, wire.Rules):
        lines = [_citation(r, data.edition) for r in data.entries]
    elif isinstance(data, wire.Content):
        lines = [f"{r.title} ({r.kind}), page {r.page}" for r in data.entries]
    elif isinstance(data, wire.History):
        lines = [c.text for c in data.entries]
    elif isinstance(data, wire.LegalActions):
        lines = []
        for option in data.entries:
            action = option.label if option.kind == "explore" else f"{option.kind.capitalize()} • {option.label}"
            detail = option.cost if isinstance(option, wire.RoomOption) else option.target_label
            lines.append(f"Preview • {action} — {detail}")
    else:
        raise Denied()
    if data.next_offset is not None:
        lines.append("More entries available. Please narrow the question.")
    text = "\n".join(lines)
    return text if 0 < len(text) <= 1900 else UNAVAILABLE


def _proposal(candidate: Candidate, preview: bool) -> Response:
    if candidate.ambiguous:
        return Response(QUESTIONS["clarify_target"])
    option = candidate.option
    description = f"{option.label} — {option.target_label}"
    review = candidate.review
    attempt = review.attempt
    if isinstance(option, wire.RoomOption):
        text = f"{option.label}. Cost · {option.cost}."
    elif option.kind == "move":
        cost = mechanics.movement_cost(review.scene, attempt)
        text = f"{description} would use up to {cost} ft of movement."
    elif option.kind == "explore":
        cost = "use your scene action" if attempt.costs else "require no action cost"
        test = attempt.definition.resolution
        if isinstance(test, Check):
            description = f"{test.skill.capitalize()} check — {option.target_label}"
        elif isinstance(test, Save):
            description = f"{test.ability.upper()} save — {option.target_label}"
        text = f"{description} would {cost}."
        if isinstance(review.scene, RoomScene):
            text += " One minute will pass."
    else:
        if option.kind == "cast":
            cost = f"a level {attempt.definition.resolution.level} slot"
        elif option.kind == "item":
            cost = "one item charge" + (" and one counter use" if len(attempt.costs) == 3 else "")
        else:
            cost = "one counter use"
        text = f"{description} would use your action and {cost}."
    if preview:
        return Response(f"{text} Nothing was spent.")
    return Response(f"{text} Confirm this action within two minutes? No cost until confirmed.", candidate)


@dataclass(frozen=True)
class ActionCoordinator:
    store: "Store"
    provider: ToolProvider
    limits: ToolLimits = ToolLimits()
    scopes: frozenset[Scope] | None = None

    def enabled_for(self, grant: Grant) -> bool:
        if self.scopes is None:  # Existing explicitly injected offline providers.
            return True
        actor = grant.actor
        return Scope(guild_id=actor.guild_id, channel_id=actor.channel_id, campaign_id=grant.campaign_id) in self.scopes

    async def matches_import(self, actor: Actor, grant: Grant, number: int, request: Invocation) -> bool:
        # The legacy grammar accepts any short name. Only an enabled recipe is an exact command.
        _, scene = await self.store.read_gameplay(actor, grant, number)
        return bool(isinstance(scene, Encounter) and scene.automation and scene.automation.lookup(request))

    async def interpret(self, actor: Actor, grant: Grant, action: str, number: int) -> Response:
        if type(action) is not str or not action.strip() or len(action) > 512 or not action.isprintable():
            raise Denied()
        if not self.enabled_for(grant):
            raise Denied()
        registry = await GameplayTools.bind(self.store, actor, grant, number)
        reads: dict[str, ToolResult] = {}

        async def lookup(call: ToolCall) -> ToolResult:
            result = await registry.lookup(call)
            reads[call.id] = result
            return result

        result = await self.provider.complete_with_tools(
            Request(prompts.ACTION_VERSION, prompts.ACTION_SYSTEM, action, 1024),
            tools=registry.tools,
            lookup=lookup,
            final=Decision,
            limits=self.limits,
        )
        if type(result) is not Decision:
            raise Denied()
        choice = validate(Decision, result.dict(exclude_unset=True)).choice
        if isinstance(choice, Select):
            candidate = await registry.validate_proposal(wire.Proposal(action_ref=choice.action_ref))
            # A question mark can only restrict a proposal. Only a private click authorizes it.
            response = _proposal(candidate, choice.kind == "preview" or "?" in action)
        elif isinstance(choice, Clarification):
            response = Response(QUESTIONS[choice.kind])
        else:
            read = reads.get(choice.call_id)
            if not read or await registry.lookup(read.call) != read:
                raise Denied()
            if choice.count:
                if not isinstance(read.content, wire.Inventory):
                    raise Denied()
                # The visible page can be partial. Count all owned stacks through M2.
                quantity = await self.store.inventory_count(actor, grant, choice.count)
                response = Response(f"{choice.count.capitalize()}: {quantity}")
            else:
                response = Response(_render(read.content))
        await registry.ensure_current()
        return replace(response, recheck=registry.ensure_current)
