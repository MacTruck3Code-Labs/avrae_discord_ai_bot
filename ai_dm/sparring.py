"""Continuation for the approved sparring profile. Each boundary is visited exactly once."""

from ai_dm.combat import Impact
from ai_dm.initiative import Held, Tactics, spend
from ai_dm.intent import Move
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.reactions import Coordinator, Expense, Throw, Window
from ai_dm.spatial import BONUS
from ai_dm.tactics import Strike, candidates


class Sparring(Coordinator):
    @property
    def profile(self) -> Tactics:
        if not isinstance(self.scene.turns.reactions, Tactics):
            raise Denied()
        return self.scene.turns.reactions

    def start(self):
        if any(not s.character.hp or s.character.sheet.fails == 3 for s in self.players.values()):
            raise Denied()
        pc = self.root.character_id
        request = self.root.request
        if isinstance(request, Move):
            self.stack.append(Window(kind="exit", caster=pc))
            return
        spent = spend(self.players[pc], self.scene.turns, request.kind)
        if isinstance(spent, Block):
            raise Denied()
        self.scene = self.scene.copy(update={"turns": spent[0]})
        self.costs.append(Expense(pc=pc, resource="action", step="pre_action"))
        if request.kind == "disengage":
            self.turns(reactions=self.profile.copy(update={"disengaged": True}))
            self.stack.append(Window(kind="disengage", caster=pc))
        elif request.kind == "ready_arc":
            self.stack.append(Window(kind="ready_arc", caster=pc))
            if not self.modern:
                self.pay(self.stack[-1], "pre_cast")
        else:
            self.hold(pc)

    def hold(self, pc):
        spell = self.root.request.kind == "ready_arc"
        held = Held(
            rules=self.root.rules,
            pc=pc,
            opponent=self.profile.duelist(pc).opponent,
            effect=self.root.request.kind,
            expires_start=self.scene.turns.round_num + 1,
            action_id=self.root.phase.action_id,
            concentrating=spell,
            costs=("action", "slot:1") if spell else ("action",),
        )
        self.turns(reactions=self.profile.copy(update={"held": (*self.profile.held, held)}))
        self.outcome = "ready"

    def choice(self):
        kind = self.stack[-1].kind
        if kind in ("disengage", "exit", "enter"):
            return "opportunity"
        if kind == "release":
            return "release"
        return super().choice()

    def eligible(self):
        if self.stack[-1].kind in ("disengage", "exit", "enter", "release"):
            return tuple(candidates(self.scene, self.players, self.root, self.progress, self.stack[-1]))
        return super().eligible()

    def accept(self, pc, choice):
        if choice not in ("opportunity", "release"):
            return super().accept(pc, choice)
        spell = False
        if choice == "release":
            spell = self.profile.ready(pc).concentrating
            self.drop_ready(pc)
        self.strike(pc, self.stack[-1].caster, self.stack[-1].kind, spell)

    def strike(self, pc, target, timing, spell=False):
        grid = self.scene.grid
        line = self.scene.board().line(grid.locate(pc), grid.locate(target))
        if not line.direct:
            raise Denied()
        strike = self.strike_record(pc, target, timing, spell, line)
        self.progress = self.progress.copy(update={"strikes": (*self.progress.strikes, strike)})
        roll, face = self.stage(pc).sparring_attack(spell)
        self.rolls.append(Throw(pc=pc, roll=roll, faces=(face,)))
        self.stack.append(Window(kind="strike", caster=pc))

    def strike_record(self, pc, target, timing, spell, line):
        return Strike(
            pc=pc,
            timing=timing,
            step=self.progress.completed,
            line=line,
            spell=spell,
            shared=self.scene.for_player(self.players[pc].character.owner_id, pc).observable_actor(),
            roll_index=len(self.rolls),
        )

    def hit_target(self):
        return self.root.character_id

    def armor(self, pc):
        return self.players[pc].character.sheet.ac

    def hp(self, pc):
        return self.players[pc].character.hp

    def hit(self):
        pc = self.hit_target()
        strike = self.progress.strikes[-1]
        roll = self.rolls[strike.roll_index]
        face = roll.faces[0]
        ac = self.armor(pc) + BONUS[strike.line.cover] + (5 if pc in self.profile.shielded else 0)
        return face == 20 or (face != 1 and roll.roll.total >= ac)

    def resolve_strike(self):
        pc = self.hit_target()
        strike = self.progress.strikes[-1]
        critical = self.rolls[strike.roll_index].faces == (20,)
        damage = 0
        outcome = "miss"
        if self.hit():
            stage = self.stage(pc)
            roll, faces = stage.sparring_damage(critical, self.stage(strike.pc), strike.spell)
            self.save(pc, stage)
            self.rolls.append(Throw(pc=strike.pc, roll=roll, faces=faces))
            damage = roll.total
            outcome = "critical" if critical else "hit"
            self.check_concentration(pc, damage)
        impact = Impact(instance_id=pc, hp=self.hp(pc), damage=damage, outcome=outcome)
        self.impacts = (*self.impacts, impact)

    def settle(self, frame):
        pc = frame.caster
        if frame.kind == "ready_arc":
            self.hold(pc)
        elif frame.kind == "disengage":
            self.outcome = "disengaged"
        elif frame.kind == "strike":
            self.resolve_strike()
        elif not self.players[pc].character.hp:
            self.outcome = "stopped"
        elif frame.kind == "exit":
            step = self.progress.completed + 1
            cell = self.root.path[step]
            cost = self.scene.board().step_cost(cell)
            self.turns(movement=self.scene.turns.movement - cost)
            self.scene = self.scene.copy(update={"grid": self.scene.grid.moved(pc, cell)})
            self.progress = self.progress.copy(update={"completed": step, "spent": self.progress.spent + cost})
            self.stack.append(Window(kind="enter", caster=pc))
        elif frame.kind == "enter":
            self.stack.append(Window(kind="release", caster=pc))
        elif frame.kind == "release":
            if self.progress.completed == len(self.root.path) - 1:
                self.outcome = "moved"
            else:
                self.stack.append(Window(kind="exit", caster=pc))
        else:
            raise Denied()
