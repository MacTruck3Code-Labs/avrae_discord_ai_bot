"""Closed, edition-pinned human interrupts. No waits, persistence or external I/O here."""

from hashlib import sha256
from typing import Literal

from pydantic import Field, StrictBool, StrictInt, conint

from ai_dm.automation import Approved, Balance
from ai_dm.combat import Attempt, Encounter, Impact
from ai_dm.database.models import DiscordId, Identifier, Phase, PlayerState, Record, Revision, Roll, Rules, Scope
from ai_dm.initiative import Effects, Patrol, Tactics, spend
from ai_dm.intent import EndTurn, Invocation
from ai_dm import effects, tactics
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.spatial import BONUS

Choice = Literal["opportunity", "release", "shield", "counterspell", "decline", "skip", "timeout"]
LEVEL = {"ready_arc": 1, "shield": 1, "counterspell": 3, "fireball": 3}


class Window(Record):
    kind: Literal[
        "activate",
        "disengage",
        "exit",
        "enter",
        "release",
        "strike",
        "ready_arc",
        "hit",
        "fireball",
        "shield",
        "counterspell",
    ]
    caster: Identifier
    passed: tuple[Identifier, ...] = ()


class Expense(Record):
    pc: Identifier
    resource: Identifier
    step: Literal["pre_action", "pre_cast", "reaction", "settle"]


class Throw(Record):
    pc: Identifier
    roll: Roll
    faces: tuple[conint(strict=True, ge=1, le=20), ...]
    dc: StrictInt | None = None


class Response(Record):
    by: DiscordId
    pc: Identifier
    choice: Choice


class Journal(Record):
    """One immutable phase, including the entire continuation needed after process loss."""

    scope: Scope
    rules: Rules
    phase: Phase
    previous_phase_id: Identifier | None
    interaction_id: DiscordId
    revision: Revision
    committed_revision: Revision
    root: Attempt | tactics.Maneuver
    progress: tactics.PatrolProgress | tactics.Progress | None = None
    stack: tuple[Window, ...]
    eligible: tuple[Identifier, ...]
    owners: tuple[DiscordId, ...]
    choices: tuple[Choice, ...]
    deadline: Revision | None
    response: Response | None
    costs: tuple[Expense, ...]
    rolls: tuple[Throw, ...]
    impacts: tuple[Impact, ...]
    changes: tuple[effects.Change, ...] = ()
    waiting: StrictBool
    outcome: Literal["ended", "moved", "stopped", "ready", "disengaged", "waiting", "countered", "blast", "hit", "miss"]
    pin: Identifier
    automation: Approved | None = None
    balances: tuple[Balance, ...] = ()
    version: Literal["reactions-v1"] = "reactions-v1"


class Ticket(Record):
    """Only this actor-specific projection crosses the service boundary."""

    phase: Phase
    revision: Revision
    scope: Scope
    actor: DiscordId
    pin: Identifier
    summary: str
    history: tuple[str, ...] = ()
    choices: tuple[Choice, ...] = ()
    operator: StrictBool = False
    movement: StrictBool = False
    deadline: Revision | None = Field(...)

    @property
    def message(self) -> str:
        return " ".join((self.summary, *self.history))


def validate_roster(scene, roster):
    if (
        not scene.turns.reactions
        or not scene.board()
        or scene.blocked()
        or any(t.defenses() is None for t in scene.targets)
        or any(v.caster_effects for v in (scene, *scene.others))
        or any(seat.visible is None for seat in scene.turns.order)
    ):
        raise Denied()
    profile = scene.turns.reactions
    for state, seat in zip(roster, scene.turns.order, strict=True):
        pc = state.character
        view = scene.for_player(pc.owner_id, pc.character_id)
        if isinstance(profile, Effects):
            if (
                (pc.hp and (pc.sheet.fails or pc.sheet.successes))
                or (pc.sheet.successes == 3 and pc.sheet.fails)
                or (profile.ready(pc.character_id) and (not pc.hp or scene.turns.has(pc.character_id, "incapacitated")))
            ):
                raise Denied()
        if isinstance(profile, Patrol):
            # Check all designated observers before the first roll or wait,
            # including later responders on a resumed or nested path.
            opponent = profile.duelist(pc.character_id).opponent
            if any(order.npc == opponent for order in profile.orders):
                subject = tactics.opponent(view, pc.character_id, opponent)
                if subject is None or subject.visible is None:
                    raise Denied()
        if (
            scene.turns.member(pc.owner_id, pc.character_id) != seat
            # Missing mandatory sight facts cannot silently remove a possible nested decision.
            or any(view.permits_actor(other.character_id) is None for other in scene.turns.order)
            or state.rules != scene.turns.rules
            or state.scope != scene.turns.scope
            or (pc.sheet.beyond and pc.sheet.beyond.rules != state.rules)
            or (pc.sheet.beyond and set(view.facts.prepared).intersection({"shield", "counterspell"}))
        ):
            raise Denied()


class Coordinator:
    """One detached transaction attempt. A single reaction per seat bounds nesting to four casts plus root."""

    def __init__(
        self, scene: Encounter, roster: tuple[PlayerState, ...], root: Attempt | tactics.Maneuver, *, settled=False
    ):
        validate_roster(scene, roster)
        if isinstance(root.request, Invocation):
            release = scene.automation
            recipe = release.lookup(root.request) if release else None
            if not recipe or root.definition != release.bound_definition(recipe, scene.facts.manifest):
                raise Denied()
        self.scene = scene
        self.players = {s.character.character_id: s for s in roster}
        self.root = root
        self.progress = tactics.Progress() if isinstance(root, tactics.Maneuver) else None
        self.stack = []
        self.costs = []
        self.rolls = []
        self.impacts = ()
        self.changes = []
        self.balances = ()
        self.outcome = "waiting"
        seat = scene.turns.member(root.actor_id, root.character_id)
        expected = scene.turns.order.index(seat)
        number = root.round_num
        if settled:
            # Terminal dispatch reopens the original actor's receipt after the PC cursor advanced.
            if not isinstance(root.request, EndTurn) or not isinstance(scene.turns.reactions, Patrol):
                raise Denied()
            expected = (expected + 1) % len(scene.turns.order)
            number += int(expected == 0)
        if (
            root.scope != scene.turns.scope
            or root.rules != scene.turns.rules
            or expected != scene.turns.current
            or root.encounter_id != scene.encounter_id
            or number != scene.turns.round_num
            or (isinstance(root, Attempt) and not root.geometry)
        ):
            raise Denied()

    @property
    def stack_limit(self):
        # An NPC strike can leave an activation or PC movement below four player reactions.
        return 6 if isinstance(self.scene.turns.reactions, Patrol) else 5

    @property
    def modern(self):
        return self.root.rules.edition == "2024"

    def pin(self, journal: Journal) -> str:
        # Exact post-cost snapshot. Includes policy, geometry, manifest, initiative, all owners and sheets.
        omitted = set() if self.scene.automation else {"automation"}
        data = [self.scene.json(sort_keys=True, exclude=omitted)]
        data.extend(s.character.json(sort_keys=True) for s in self.players.values())
        # Preserve the exact digest of older, non-movement checkpoints.
        ignored = {"pin"} if journal.progress else {"pin", "progress"}
        if journal.automation is None:
            ignored.add("automation")
        if not journal.balances:
            ignored.add("balances")
        if not journal.changes:
            ignored.add("changes")
        data.append(journal.json(sort_keys=True, exclude=ignored))
        return sha256("\n".join(data).encode()).hexdigest()

    def restore(self, entry: Journal):
        if entry.pin != self.pin(entry) or entry.committed_revision != entry.revision + 1:
            raise Denied()
        if (entry.progress is None) != (self.progress is None):
            raise Denied()
        if entry.automation != self.scene.automation:
            raise Denied()
        self.balances = entry.balances
        self.progress = entry.progress
        self.stack = list(entry.stack)
        self.costs = list(entry.costs)
        self.rolls = list(entry.rolls)
        self.impacts = entry.impacts
        self.changes = list(entry.changes)
        self.outcome = entry.outcome
        if entry.waiting:
            if not 1 <= len(self.stack) <= self.stack_limit or not entry.eligible or self.eligible() != entry.eligible:
                raise Denied()
            if entry.owners != tuple(self.players[k].character.owner_id for k in entry.eligible):
                raise Denied()
            if entry.choices != (self.choice(), "decline"):
                raise Denied()

    def stage(self, pc):
        from ai_dm.integrations.avrae import Detached

        return Detached(self.players[pc])

    def save(self, pc, stage):
        self.players[pc] = self.players[pc].copy(update={"character": stage.character()})

    def turns(self, **changes):
        self.scene = self.scene.copy(update={"turns": self.scene.turns.replace(**changes)})

    def pay(self, frame, step):
        pc, level = frame.caster, LEVEL[frame.kind]
        stage = self.stage(pc)
        stage.use_slot(level)
        self.save(pc, stage)
        profile = self.scene.turns.reactions
        if self.modern and isinstance(profile, Tactics):
            self.turns(reactions=profile.copy(update={"slot_users": (*profile.slot_users, pc)}))
        self.costs.append(Expense(pc=pc, resource=f"slot:{level}", step=step))

    def hit_target(self):
        return self.root.subject.instance_id

    def hit(self):
        roll = self.rolls[0]
        face = min(roll.faces)
        target = self.root.affected[0]
        shield = target.instance_id in self.scene.turns.reactions.shielded
        ac = target.ac + BONUS[self.root.geometry.aim.cover] + (5 if shield else 0)
        return face == 20 or (face != 1 and roll.roll.total >= ac)

    def start(self):
        if not isinstance(self.scene.turns.reactions, Effects) and any(
            not s.character.hp or s.character.sheet.fails == 3 for s in self.players.values()
        ):
            raise Denied()
        root = self.root
        pc = root.character_id
        spent = spend(self.players[pc], self.scene.turns, root.request.kind)
        if isinstance(spent, Block) or spent[1] != root.costs[0]:
            raise Denied()
        self.scene = self.scene.copy(update={"turns": spent[0]})
        self.costs.append(Expense(pc=pc, resource=spent[1].resource_id, step="pre_action"))
        if root.request.spell_id:
            profile = self.scene.turns.reactions
            if self.modern and isinstance(profile, Tactics) and pc in profile.slot_users:
                raise Denied()
            self.stack.append(Window(kind="fireball", caster=pc))
            if not self.modern:
                self.pay(self.stack[-1], "pre_cast")
        else:
            stage = self.stage(pc)
            effect = root.definition.resolution
            if isinstance(root.request, Invocation):
                if len(self.balances) != 1 or self.balances[0].event is not None:
                    raise Denied()
                item = self.balances[0].before
                recipe = self.scene.automation.lookup(root.request)
                if (
                    item.owner_id != root.actor_id
                    or item.character_id != pc
                    or not self.scene.automation.matches(recipe, item)
                ):
                    raise Denied()
                if recipe.effect.counter:
                    stage.use_counter(effect.counter)
            else:
                stage.use_counter(effect.counter)
            self.save(pc, stage)
            for cost in root.costs[1:]:
                self.costs.append(Expense(pc=pc, resource=cost.resource_id, step="pre_action"))
            self.attack(pc, False)
            self.stack.append(Window(kind="hit", caster=pc))

    def choice(self):
        return "shield" if self.stack[-1].kind in ("hit", "strike") else "counterspell"

    def eligible(self):
        top, choice = self.stack[-1], self.choice()
        turns, grid, board = self.scene.turns, self.scene.grid, self.scene.board()
        if choice == "counterspell":
            caster = self.players[top.caster].character
            if not turns.member(caster.owner_id, top.caster).visible:
                return ()
        result = []
        for key, state in self.players.items():
            pc = state.character
            observer = self.scene.for_player(pc.owner_id, key)
            facts = observer.facts
            if (
                not pc.hp
                or pc.sheet.fails == 3
                or turns.has(key, "incapacitated")
                or key == top.caster
                or key in turns.reacted
                or key in top.passed
                or not facts.can_act
                or choice not in facts.prepared
                or not facts.components_available
                or not pc.sheet.slots.get(str(LEVEL[choice]))
                or (self.modern and any(f.caster == key and f.kind in LEVEL for f in self.stack))
                or (self.modern and isinstance(turns.reactions, Tactics) and key in turns.reactions.slot_users)
            ):
                continue
            if choice == "shield":
                if key != self.hit_target() or not self.hit():
                    continue
            else:
                line = board.line(grid.locate(key), grid.locate(top.caster))
                if observer.permits_actor(top.caster) is not True or not line.direct or line.feet > 60:
                    continue
            result.append(key)
        return tuple(result)

    def respond(self, decision: Response):
        """Authority for audited skips and elapsed campaign timeouts lives at the transaction boundary."""
        top = self.stack[-1]
        pc = decision.pc
        if pc != self.eligible()[0]:
            raise Denied()
        if decision.choice == "decline" and self.players[pc].character.owner_id != decision.by:
            raise Denied()
        if decision.choice in ("decline", "skip", "timeout"):
            self.stack[-1] = top.copy(update={"passed": (*top.passed, pc)})
            return
        if (
            decision.choice != self.choice()
            or self.players[pc].character.owner_id != decision.by
            or len(self.stack) >= self.stack_limit
        ):
            raise Denied()
        self.turns(reacted=(*self.scene.turns.reacted, pc))
        self.costs.append(Expense(pc=pc, resource="reaction", step="reaction"))
        self.accept(pc, decision.choice)

    def accept(self, pc, choice):
        self.stack.append(Window(kind=choice, caster=pc))
        if not self.modern:
            self.pay(self.stack[-1], "pre_cast")

    def counter(self, caster):
        # All three supported spells are level three or lower. Legacy needs no ability check.
        if not self.modern:
            return True
        target = self.stack[-1].caster
        stats = self.players[caster].character.sheet.stats
        dc = 8 + stats.prof_bonus + stats.intelligence // 2 - 5
        return self.test(target, "con", dc, self.scene.turns) < dc

    def test(self, pc, key, dc, turns):
        stage = self.stage(pc)
        roll, faces = stage.effect_roll(key, turns)
        self.rolls.append(Throw(pc=pc, roll=roll, faces=faces, dc=dc))
        if key == "death":
            self.save(pc, stage)
        return roll.total

    def drop_ready(self, pc):
        profile = self.scene.turns.reactions
        self.turns(reactions=profile.copy(update={"held": tuple(h for h in profile.held if h.pc != pc)}))

    def attack(self, pc, spell):
        poisoned = self.scene.turns.has(pc, "poisoned")
        roll, faces = self.stage(pc).attack(spell=spell, poisoned=poisoned)
        self.rolls.append(Throw(pc=pc, roll=roll, faces=faces))

    def wound(self, attacker, pc, critical, kind):
        roll, faces = self.stage(attacker).damage_roll(kind, critical)
        self.rolls.append(Throw(pc=attacker, roll=roll, faces=faces))
        element = {"arc": "force", "melee": "piercing", "lightning": "lightning"}[kind]
        return effects.damage(self, pc, roll.total, element, critical, kind, self.scene.turns)

    def damage(self):
        pc = self.root.subject.instance_id
        critical = min(self.rolls[0].faces) == 20
        self.outcome = "hit" if self.hit() else "miss"
        damage = 0
        if self.outcome == "hit":
            damage = self.wound(self.root.character_id, pc, critical, "lightning")
        self.impacts = (
            Impact(
                instance_id=pc,
                hp=self.players[pc].character.hp,
                damage=damage,
                outcome="critical" if critical else self.outcome,
            ),
        )

    async def advance(self):
        # A PC route is limited by movement (200 steps), with at most four
        # reacting PCs and four patrol members. Fail closed on a cyclic continuation.
        remaining = 700
        while self.stack:
            remaining -= 1
            if remaining < 0:
                raise Denied()
            if self.eligible():
                return
            frame = self.stack.pop()
            if frame.kind not in LEVEL and frame.kind != "hit":
                self.settle(frame)
                continue
            if frame.kind == "hit":
                self.damage()
                break
            if self.modern:
                self.pay(frame, "settle")
            if frame.kind == "counterspell":
                if self.counter(frame.caster):
                    cancelled = self.stack.pop()
                    if cancelled.kind in ("fireball", "ready_arc"):
                        self.outcome = "countered"
            elif frame.kind == "ready_arc":
                self.settle(frame)
            elif frame.kind == "shield":
                profile = self.scene.turns.reactions
                self.turns(reactions=profile.copy(update={"shielded": (*profile.shielded, frame.caster)}))
            else:
                from ai_dm.integrations.avrae import Detached

                state = self.players[frame.caster].copy(update={"revision": self.root.revision})
                result = await Detached(state).paid_blast(self.root)
                for roll, faces in zip(result.rolls, result.faces, strict=True):
                    self.rolls.append(Throw(pc=frame.caster, roll=roll, faces=faces))
                self.impacts = result.impacts
                hp = {i.instance_id: i.hp for i in result.impacts}
                targets = tuple(t.copy(update={"hp": hp.get(t.instance_id, t.hp)}) for t in self.scene.targets)
                self.scene = self.scene.copy(update={"targets": targets})
                self.outcome = "blast"
        # Post-action boundary. This version has no approved post-action interrupts.
        if self.stack or self.outcome == "waiting":
            raise Denied()

    def settle(self, frame):
        raise Denied()

    def checkpoint(self, revision, interaction_id, previous, response, now, *, settings=None):
        waiting = bool(self.stack)
        timeout = (settings or self.scene.turns.reactions).auto_decline_seconds
        phase = Phase(action_id=self.root.phase.action_id, phase_id=f"window:{revision+1}" if waiting else "resolve")
        eligible = self.eligible() if waiting else ()
        entry = Journal(
            phase=phase,
            scope=self.root.scope,
            rules=self.root.rules,
            previous_phase_id=previous.phase_id if previous else None,
            revision=revision,
            committed_revision=revision + 1,
            interaction_id=interaction_id,
            root=self.root,
            progress=self.progress,
            stack=self.stack,
            eligible=eligible,
            owners=tuple(self.players[k].character.owner_id for k in eligible),
            choices=(self.choice(), "decline") if waiting else (),
            deadline=now + timeout * 1000 if timeout and waiting else None,
            response=response,
            costs=self.costs,
            rolls=self.rolls,
            impacts=self.impacts,
            changes=self.changes,
            outcome=self.outcome,
            waiting=waiting,
            pin="pending",
            automation=self.scene.automation,
            balances=self.balances,
        )
        return entry.copy(update={"pin": self.pin(entry)})


def party(entry: Journal, scene: Encounter) -> str | None:
    # Repeated notices could reveal how many decisions or nested casts took place.
    if entry.waiting and entry.previous_phase_id is not None:
        return None
    if isinstance(entry.root, tactics.Maneuver):
        return tactics.public(entry, scene)
    if not entry.root.public_result or not scene.shared_target(entry.root.subject):
        return None
    if entry.root.request.target == "npc" and not entry.waiting:
        # Legacy party templates name a specific creature. Keep other outcomes private.
        return None
    if entry.root.request.target == "partner":
        if not any(s.character_id == entry.root.subject.instance_id and s.visible is True for s in scene.turns.order):
            return None
    if isinstance(entry.root.request, Invocation) and not entry.waiting:
        return {
            "countered": "A party member begins casting a spell. The spell dissipates.",
            "blast": "A party member casts a spell. A burst of flame catches the targeted goblin.",
            "hit": "A party member fires a bolt of lightning. It hits their sparring partner.",
            "miss": "A party member fires a bolt of lightning. It misses their sparring partner.",
        }[entry.outcome] + effects.observable(entry.changes, scene)
    return {
        "waiting": "Play is paused for a decision. Check privately with `/avrae-dm action:Check my reaction`.",
        "countered": "A party member begins casting Fireball. The spell dissipates.",
        "blast": "A party member casts Fireball. The blast catches the targeted goblin.",
        "hit": "A party member fires a Spark Lance. It hits their sparring partner.",
        "miss": "A party member fires a Spark Lance. It misses their sparring partner.",
    }[entry.outcome] + effects.observable(entry.changes, scene)


def project(entry: Journal, pc: str | None, user_id: int, operator: bool) -> Ticket:
    """Only actor-specific text and buttons are rendered. The binding fields stay server-side."""
    answers = ()
    history = []
    if operator:
        if entry.waiting:
            answers = ("skip",)
            text = "Skip the current decision without spending a reaction? This will be recorded."
        elif entry.response and entry.response.by == user_id:
            text = "Decision recorded."
        else:
            raise Denied()
    else:
        mine = [c for c in entry.costs if c.pc == pc]
        receipt = entry.response and entry.response.by == user_id
        if entry.waiting and pc == entry.eligible[0] and user_id == entry.owners[0]:
            answers = entry.choices
            spell = answers[0]
            if spell == "opportunity":
                event = {"exit": "is leaving your reach", "enter": "entered your reach", "disengage": "disengaged"}[
                    entry.stack[-1].kind
                ]
                text = f"Your partner {event}. Spend your reaction on an opportunity attack, or decline?"
            elif spell == "release":
                text = (
                    "Your sparring partner took a step. Use your reaction to release your readied action, or decline?"
                )
            else:
                trigger = "An attack hit you." if spell == "shield" else "You see a spell being cast."
                text = f"{trigger} Use your reaction and a level {LEVEL[spell]} slot for {spell.title()}, or decline?"
        elif (
            mine
            or receipt
            or pc == entry.root.character_id
            or any(b.after.character_id == pc for b in entry.balances)
            or any(c.pc == pc for c in entry.changes)
            or any(t.pc == pc for t in entry.rolls)
            or (entry.progress and any(i.instance_id == pc for i in entry.impacts))
        ):
            text = "Decision recorded." if receipt else "Action recorded."
        else:
            raise Denied()
        if pc == entry.root.character_id and entry.progress:
            text += " " + tactics.summary(entry)
            if entry.root.path:
                text += f" Spent {entry.progress.spent} feet of movement."
        elif pc == entry.root.character_id and isinstance(entry.root.request, Invocation) and not entry.waiting:
            text += {
                "countered": " Your spell was interrupted.",
                "blast": " Your spell resolved.",
                "hit": " Your lightning bolt hit.",
                "miss": " Your lightning bolt missed.",
            }[entry.outcome]
        elif pc == entry.root.character_id:
            text += (
                " "
                + {
                    "waiting": "Waiting for a decision. Use `/avrae-dm action:Check my reaction` for the outcome.",
                    "countered": "Fireball was interrupted.",
                    "blast": "Fireball resolved.",
                    "hit": "Spark Lance hit.",
                    "miss": "Spark Lance missed.",
                }[entry.outcome]
            )
        if mine:
            resources = {"action": "action", "reaction": "reaction", "slot:1": "level 1 slot", "slot:3": "level 3 slot"}
            if isinstance(entry.root.request, Invocation):
                resources.update({c.resource: "one counter use" for c in mine if c.resource.startswith("counter:")})
            text += " Spent " + ", ".join(resources.get(c.resource, "one charge") for c in mine) + "."
        for balance in entry.balances:
            if balance.after.character_id == pc and balance.after.owner_id == user_id:
                action = "Recharged" if balance.event else "Item used"
                text += f" {action}. Charges remaining {balance.after.charges}/{balance.after.max_charges}."
        text += effects.receipt(entry, pc)
        for t in entry.rolls:
            if t.pc == pc and t.roll.roll_id == "death":
                history.append(f"Death roll {t.roll.total} (natural {t.faces[0]}).")
            if t.pc == pc and t.roll.roll_id == "perception":
                history.append(f"Perception roll {t.roll.total}.")
            if t.pc == pc and t.roll.roll_id == "concentration":
                status = "kept" if t.roll.total >= t.dc else "lost"
                history.append(f"Constitution save {t.roll.total}. You {status} concentration.")
            if t.pc == pc and t.roll.roll_id in ("attack", "fire", "lightning", "con", "arc", "melee"):
                history.append(f"{t.roll.roll_id.title()} roll {t.roll.total}.")
        if entry.progress:
            received = [i for i in entry.impacts if i.instance_id == pc]
            if received and not entry.changes:
                history.append(f"You have {received[-1].hp} HP remaining.")
            for strike, impact in zip(entry.progress.strikes, entry.impacts):
                if strike.pc == pc:
                    result = {"critical": "was a critical hit", "hit": "hit", "miss": "missed"}[impact.outcome]
                    history.append(f"Your attack {result}.")
    return Ticket(
        phase=entry.phase,
        scope=entry.scope,
        actor=user_id,
        pin=entry.pin,
        revision=entry.committed_revision,
        summary=text,
        history=history,
        choices=answers,
        operator=operator,
        movement=bool(
            entry.progress
            and not entry.waiting
            and (
                entry.progress.completed
                or (
                    isinstance(entry.progress, tactics.PatrolProgress)
                    and any(t.spent for t in entry.progress.activations)
                )
            )
        ),
        deadline=entry.deadline,
    )
