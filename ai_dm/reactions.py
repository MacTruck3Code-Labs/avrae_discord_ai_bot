"""Closed, edition-pinned human interrupts. No waits, persistence or external I/O here."""

from hashlib import sha256
from typing import Literal

from pydantic import Field, StrictBool, conint

from ai_dm.combat import Attempt, Encounter, Impact
from ai_dm.database.models import DiscordId, Identifier, Phase, PlayerState, Record, Revision, Roll, Rules, Scope
from ai_dm.initiative import spend
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.spatial import BONUS

Choice = Literal["shield", "counterspell", "decline", "skip", "timeout"]
LEVEL = {"shield": 1, "counterspell": 3, "fireball": 3}


class Window(Record):
    kind: Literal["hit", "fireball", "shield", "counterspell"]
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
    dc: int | None = None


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
    root: Attempt
    stack: tuple[Window, ...]
    eligible: tuple[Identifier, ...]
    choices: tuple[Choice, ...]
    deadline: Revision | None
    response: Response | None
    costs: tuple[Expense, ...]
    rolls: tuple[Throw, ...]
    impacts: tuple[Impact, ...]
    waiting: StrictBool
    outcome: Literal["waiting", "countered", "blast", "hit", "miss"]
    pin: Identifier
    version: Literal["reactions-v1"] = "reactions-v1"


class Ticket(Record):
    """Only this actor-specific projection crosses the service boundary."""

    phase: Phase
    revision: Revision
    message: str
    choices: tuple[Choice, ...] = ()
    operator: StrictBool = False
    deadline: Revision | None = Field(...)


def validate_roster(scene, roster):
    if (
        not scene.turns.reactions
        or not scene.board()
        or scene.blocked()
        or any(v.caster_effects for v in (scene, *scene.others))
        or any(seat.visible is None for seat in scene.turns.order)
        or any(not s.character.hp or s.character.sheet.fails == 3 for s in roster)
    ):
        raise Denied()
    for state, seat in zip(roster, scene.turns.order, strict=True):
        pc = state.character
        view = scene.for_player(pc.owner_id, pc.character_id)
        if (
            scene.turns.member(pc.owner_id, pc.character_id) != seat
            or state.rules != scene.turns.rules
            or state.scope != scene.turns.scope
            or (pc.sheet.beyond and pc.sheet.beyond.rules != state.rules)
            or (pc.sheet.beyond and set(view.facts.prepared).intersection(LEVEL.keys() - {"fireball"}))
        ):
            raise Denied()


class Coordinator:
    """One detached transaction attempt. A single reaction per seat bounds nesting to four casts plus root."""

    def __init__(self, scene: Encounter, roster: tuple[PlayerState, ...], root: Attempt):
        validate_roster(scene, roster)
        self.scene = scene
        self.players = {s.character.character_id: s for s in roster}
        self.root = root
        self.stack = []
        self.costs = []
        self.rolls = []
        self.impacts = ()
        self.outcome = "waiting"
        if (
            root.scope != scene.turns.scope
            or root.rules != scene.turns.rules
            or root.character_id != scene.turns.active.character_id
            or root.actor_id != scene.turns.active.owner_id
            or root.encounter_id != scene.encounter_id
            or root.round_num != scene.turns.round_num
            or not root.geometry
        ):
            raise Denied()

    @property
    def modern(self):
        return self.root.rules.edition == "2024"

    def pin(self, journal: Journal) -> str:
        # Exact post-cost snapshot. Includes policy, geometry, manifest, initiative, all owners and sheets.
        parts = [self.scene, *(s.character for s in self.players.values())]
        data = [part.json(sort_keys=True) for part in parts]
        data.append(journal.json(sort_keys=True, exclude={"pin"}))
        return sha256("\n".join(data).encode()).hexdigest()

    def restore(self, entry: Journal):
        if entry.pin != self.pin(entry) or entry.committed_revision != entry.revision + 1:
            raise Denied()
        self.stack = list(entry.stack)
        self.costs = list(entry.costs)
        self.rolls = list(entry.rolls)
        self.impacts = entry.impacts
        self.outcome = entry.outcome
        if entry.waiting:
            if not 1 <= len(self.stack) <= 5 or not entry.eligible or self.eligible() != entry.eligible:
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
        self.costs.append(Expense(pc=pc, resource=f"slot:{level}", step=step))

    def hit(self):
        roll = self.rolls[0]
        face = roll.faces[0]
        target = self.root.affected[0]
        shield = target.instance_id in self.scene.turns.reactions.shielded
        ac = target.ac + BONUS[self.root.geometry.aim.cover] + (5 if shield else 0)
        return face == 20 or (face != 1 and roll.roll.total >= ac)

    def start(self):
        root = self.root
        pc = root.character_id
        spent = spend(self.players[pc], self.scene.turns, root.request.kind)
        if isinstance(spent, Block) or spent[1] != root.costs[0]:
            raise Denied()
        self.scene = self.scene.copy(update={"turns": spent[0]})
        self.costs.append(Expense(pc=pc, resource=spent[1].resource_id, step="pre_action"))
        if root.request.spell_id:
            self.stack.append(Window(kind="fireball", caster=pc))
            if not self.modern:
                self.pay(self.stack[-1], "pre_cast")
        else:
            stage = self.stage(pc)
            effect = root.definition.resolution
            stage.use_counter(effect.counter)
            self.save(pc, stage)
            self.costs.append(Expense(pc=pc, resource=root.costs[1].resource_id, step="pre_action"))
            roll, face = stage.lance_attack(effect)
            self.rolls.append(Throw(pc=pc, roll=roll, faces=(face,)))
            self.stack.append(Window(kind="hit", caster=pc))

    def choice(self):
        return "shield" if self.stack[-1].kind == "hit" else "counterspell"

    def eligible(self):
        top, choice = self.stack[-1], self.choice()
        turns, grid, board = self.scene.turns, self.scene.grid, self.scene.board()
        caster = self.players[top.caster].character
        if choice == "counterspell" and not turns.member(caster.owner_id, top.caster).visible:
            return ()
        result = []
        for key, state in self.players.items():
            pc = state.character
            facts = self.scene.for_player(pc.owner_id, key).facts
            if (
                key == top.caster
                or key in turns.reacted
                or key in top.passed
                or not facts.can_act
                or choice not in facts.prepared
                or not facts.components_available
                or not pc.sheet.slots.get(str(LEVEL[choice]))
                or (self.modern and any(f.caster == key and f.kind != "hit" for f in self.stack))
            ):
                continue
            if choice == "shield":
                if key != self.root.subject.instance_id or not self.hit():
                    continue
            else:
                line = board.line(grid.locate(key), grid.locate(top.caster))
                if not line.direct or line.feet > 60:
                    continue
            result.append(key)
        return tuple(result)

    def respond(self, decision: Response):
        top = self.stack[-1]
        pc = decision.pc
        if pc != self.eligible()[0]:
            raise Denied()
        if decision.choice in ("decline", "skip", "timeout"):
            self.stack[-1] = top.copy(update={"passed": (*top.passed, pc)})
            return
        if (
            decision.choice != self.choice()
            or self.players[pc].character.owner_id != decision.by
            or len(self.stack) >= 5
        ):
            raise Denied()
        self.turns(reacted=(*self.scene.turns.reacted, pc))
        self.costs.append(Expense(pc=pc, resource="reaction", step="reaction"))
        self.stack.append(Window(kind=decision.choice, caster=pc))
        if not self.modern:
            self.pay(self.stack[-1], "pre_cast")

    def counter(self, caster):
        # All three supported spells are level three or lower. Legacy needs no ability check.
        if not self.modern:
            return True
        target = self.stack[-1].caster
        stats = self.players[caster].character.sheet.stats
        dc = 8 + stats.prof_bonus + stats.intelligence // 2 - 5
        stage = self.stage(target)
        roll = stage.save("con")
        self.rolls.append(Throw(pc=target, roll=roll, faces=(roll.total - stage.save_modifier("con"),), dc=dc))
        return roll.total < dc

    def damage(self):
        pc = self.root.subject.instance_id
        critical = self.rolls[0].faces == (20,)
        self.outcome = "hit" if self.hit() else "miss"
        damage = 0
        if self.outcome == "hit":
            stage = self.stage(pc)
            roll, faces = stage.lance_damage(critical)
            self.save(pc, stage)
            self.rolls.append(Throw(pc=self.root.character_id, roll=roll, faces=faces))
            damage = roll.total
        self.impacts = (
            Impact(
                instance_id=pc,
                hp=self.players[pc].character.hp,
                damage=damage,
                outcome="critical" if critical else self.outcome,
            ),
        )

    async def advance(self):
        while self.stack:
            if self.eligible():
                return
            frame = self.stack.pop()
            if frame.kind == "hit":
                self.damage()
                break
            if self.modern:
                self.pay(frame, "settle")
            if frame.kind == "counterspell":
                if self.counter(frame.caster):
                    cancelled = self.stack.pop()
                    if cancelled.kind == "fireball":
                        self.outcome = "countered"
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

    def checkpoint(self, revision, interaction_id, previous, response, now):
        waiting = bool(self.stack)
        timeout = self.scene.turns.reactions.auto_decline_seconds
        phase = Phase(action_id=self.root.phase.action_id, phase_id=f"window:{revision+1}" if waiting else "resolve")
        entry = Journal(
            phase=phase,
            scope=self.root.scope,
            rules=self.root.rules,
            previous_phase_id=previous.phase_id if previous else None,
            revision=revision,
            committed_revision=revision + 1,
            interaction_id=interaction_id,
            root=self.root,
            stack=self.stack,
            eligible=self.eligible() if waiting else (),
            choices=(self.choice(), "decline") if waiting else (),
            deadline=now + timeout if timeout and waiting else None,
            response=response,
            costs=self.costs,
            rolls=self.rolls,
            impacts=self.impacts,
            outcome=self.outcome,
            waiting=waiting,
            pin="pending",
        )
        return entry.copy(update={"pin": self.pin(entry)})
