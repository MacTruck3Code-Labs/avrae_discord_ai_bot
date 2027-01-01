"""Interleave bounded NPC activations with sparring windows in the same checkpoint."""

from ai_dm import effects, npc, tactics
from ai_dm.initiative import Effects, Patrol, end_turn
from ai_dm.intent import EndTurn
from ai_dm.permissions import Denied
from ai_dm.planning import Block
from ai_dm.reactions import Expense, Window
from ai_dm.sparring import Sparring
from ai_dm.spatial import Occupied, Route


class PatrolEngine(Sparring):
    def start(self):
        if not isinstance(self.profile, Patrol) or self.root.character_id != self.scene.turns.active.character_id:
            raise Denied()
        if not isinstance(self.root.request, EndTurn):
            return super().start()
        turns = self.scene.turns
        ending = ()
        if isinstance(self.profile, Effects):
            from ai_dm.integrations.avrae import advance

            # Confirm native expiry before consuming outgoing events. Do not move the
            # durable PC cursor until all intervening NPC windows are settled.
            ending = turns.due(turns.active, turns.round_num, "end")
            number, index, expired = advance(self.players[self.root.character_id], turns, tuple(self.players.values()))
            if expired != {e.event_id for e in (*ending, *turns.due(turns.order[index], number, "start"))}:
                raise Denied()
            effects.boundary(self, ending, incoming=False)
        elif any(not s.character.hp or s.character.sheet.fails == 3 for s in self.players.values()):
            raise Denied()
        self.progress = tactics.PatrolProgress(activations=(), expired=ending)
        self.stack.append(Window(kind="activate", caster=self.root.character_id))

    def stage(self, pc):
        if pc in self.players:
            return super().stage(pc)
        from ai_dm.integrations.avrae import PatrolActor

        return PatrolActor(npc.target(self.scene, pc))

    def save(self, pc, stage):
        if pc in self.players:
            return super().save(pc, stage)
        targets = tuple(t.copy(update={"hp": stage.hp}) if t.instance_id == pc else t for t in self.scene.targets)
        self.scene = self.scene.copy(update={"targets": targets})

    def hp(self, pc):
        return super().hp(pc) if pc in self.players else npc.target(self.scene, pc).hp

    def armor(self, pc):
        return super().armor(pc) if pc in self.players else npc.target(self.scene, pc).ac

    def strike_record(self, pc, target, timing, spell, line):
        return tactics.DirectedStrike(
            pc=pc,
            target=target,
            timing=timing,
            step=self.progress.completed,
            line=line,
            spell=spell,
            shared=tactics.shared(self.scene, pc) and tactics.shared(self.scene, target),
            roll_index=len(self.rolls),
        )

    def hit_target(self):
        return self.progress.strikes[-1].target

    def eligible(self):
        if self.stack[-1].kind == "activate":
            return ()
        return super().eligible()

    def reaction(self, key, available):
        grid = self.scene.grid
        threats = tuple(t.copy(update={"reaction": available}) if t.npc == key else t for t in grid.threats)
        self.scene = self.scene.copy(update={"grid": grid.copy(update={"threats": threats})})

    def decide(self, order, **context):
        snapshot = self.scene
        plan = npc.plan(snapshot, self.players, order, **context)
        if not plan:
            return "pass", None
        choice = npc.select(plan.view)
        if self.scene is not snapshot or plan != npc.plan(self.scene, self.players, order, **context):
            raise Denied()
        return choice, plan.move

    def opportunity(self, frame):
        mover = frame.caster
        if not self.hp(mover) or self.profile.disengaged or self.profile.duelist(mover).exempt:
            return False
        destination = self.root.path[self.progress.completed + 1]
        for order in self.profile.orders:
            if order.opponent != mover or order.npc in frame.passed:
                continue
            choice, _ = self.decide(order, exit_to=destination)
            frame = frame.copy(update={"passed": (*frame.passed, order.npc)})
            if choice == "opportunity":
                self.reaction(order.npc, False)
                self.costs.append(Expense(pc=order.npc, resource="reaction", step="reaction"))
                self.stack.append(frame)
                self.strike(order.npc, mover, "exit")
                return True
        return False

    def update_activation(self, **changes):
        previous = self.progress.activations
        last = previous[-1].copy(update=changes)
        self.progress = self.progress.copy(update={"activations": (*previous[:-1], last)})

    def activate(self, frame):
        """One step and one attack at most. Resume only the part after the interrupted boundary."""
        if not isinstance(self.profile, Effects) and any(not s.character.hp for s in self.players.values()):
            self.outcome = "stopped"
            return
        owner = self.root.character_id
        orders = tuple(o for o in self.profile.orders if o.after == owner)
        done = self.progress.activations
        if frame.caster == owner:
            if len(done) == len(orders):
                result = end_turn(self.players[owner], self.scene.turns, tuple(self.players.values()))
                if isinstance(result, Block):
                    raise Denied()
                turns, expired = result
                self.progress = self.progress.copy(update={"expired": (*self.progress.expired, *expired)})
                self.scene = self.scene.copy(update={"turns": turns})
                if isinstance(self.profile, Effects):
                    effects.boundary(self, expired, incoming=True)
                self.outcome = "ended"
                return
            order = orders[len(done)]
            self.progress = self.progress.copy(update={"activations": (*done, tactics.Activation(npc=order.npc))})
            self.turns(reactions=self.profile.copy(update={"disengaged": False, "slot_users": ()}))
            if self.hp(order.npc):
                self.reaction(order.npc, True)
        else:
            order = orders[len(done) - 1]
            if order.npc != frame.caster:
                raise Denied()
        activation = self.progress.activations[-1]
        self.stack.append(Window(kind="activate", caster=owner))
        if activation.attacked:
            raise Denied()
        choice, move = self.decide(order, moved=bool(activation.path))
        if choice == "attack":
            self.update_activation(attacked=True)
            self.costs.append(Expense(pc=order.npc, resource="action", step="pre_action"))
            self.strike(order.npc, order.opponent, "attack")
        elif choice == "step":
            board = self.scene.board()
            if activation.path or not board or not move or len(move.path) != 1 or move.path[0].feet != 5:
                raise Denied()
            route = board.check_route(order.npc, move, order.speed)
            if isinstance(route, Occupied):
                # The next activation is already queued. Consume this attempt
                # as a pass without opening a window or asking the chooser again.
                return
            if not isinstance(route, Route) or len(route.cells) != 2:
                raise Denied()
            self.update_activation(path=route.cells)
            self.stack[-1] = Window(kind="activate", caster=order.npc)
            self.stack.append(Window(kind="exit", caster=order.npc))

    def settle(self, frame):
        if frame.kind == "activate":
            self.activate(frame)
        elif frame.kind in ("exit", "enter", "release") and frame.caster not in self.players:
            if not self.hp(frame.caster):
                return
            if frame.kind == "exit":
                path = self.progress.activations[-1].path
                cost = self.scene.board().step_cost(path[1])
                self.update_activation(spent=cost, move_index=len(self.progress.strikes))
                self.scene = self.scene.copy(update={"grid": self.scene.grid.moved(frame.caster, path[1])})
                self.stack.append(Window(kind="enter", caster=frame.caster))
            elif frame.kind == "enter":
                self.stack.append(Window(kind="release", caster=frame.caster))
        elif frame.kind != "exit" or not self.opportunity(frame):
            super().settle(frame)
