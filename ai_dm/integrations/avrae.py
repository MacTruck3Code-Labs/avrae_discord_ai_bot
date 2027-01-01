"""Detached Avrae primitives. No bot, live context, native storage or command parsing."""

from copy import deepcopy
import json
from uuid import UUID

import d20
import disnake

# Follow dbot's import order to initialize upstream circular dependencies without creating a bot.
import aliasing.helpers  # noqa: F401
from cogs5e.initiative import Combat, CombatOptions, InitiativeEffect, PlayerCombatant
from cogs5e.initiative.effects import InitPassiveEffect
from cogs5e.models.automation import Automation
from cogs5e.models.character import Character
from cogs5e.models.sheet.base import BaseStats, Saves, Skills
from cogs5e.models.sheet.resistance import Resistances
from cogs5e.models.sheet.statblock import StatBlock
from cogs5e.models.sheet.coinpurse import CoinsArgs
from cogs5e.utils import checkutils
from utils.argparser import ParsedArguments
from utils.constants import SAVE_NAMES, SKILL_NAMES, STAT_ABBREVIATIONS, STAT_NAMES

from ai_dm.initiative import Affinity, Effects, Turns, authorize_turn
from ai_dm.combat import Attempt, CombatEntry, Impact, supported
from ai_dm.rules import Attack, Cast, Check, Passive, Save
from ai_dm.database.models import Beyond, Character as PC, LocalSheet, PlayerState, Record, Revision, Roll, Rules, Scope


class Unsupported(ValueError):
    """Missing or unsupported managed state. Never retry against native collections."""


def _load(pc: PC, sheet: LocalSheet) -> Character:
    stats = BaseStats.from_dict(sheet.stats.dict())
    skills, saves = Skills.default(stats), Saves.default(stats)
    for name in sheet.proficiencies:
        if name in SAVE_NAMES:
            saves.update({name: saves[name].value + stats.prof_bonus})
        elif name in SKILL_NAMES and name not in STAT_NAMES and name != "initiative":
            skills.update({name: skills[name].value + stats.prof_bonus})
        else:
            raise Unsupported()
    source = sheet.beyond
    book = {"slots": sheet.slots.copy(), "max_slots": sheet.max_slots.copy(), "spells": []}
    if source:
        book.update(
            dc=source.dc,
            sab=source.sab,
            spell_mod=source.spell_mod,
            caster_level=source.level,
            spells=[s.dict() for s in source.spells],
        )
    return Character.from_dict({
        "owner": str(pc.owner_id),
        "upstream": pc.character_id,
        "active": False,
        "sheet_type": "local",
        "import_version": 1,
        "name": sheet.name,
        "description": "",
        "image": "",
        "stats": stats.to_dict(),
        "levels": {"classes": source.classes.copy()} if source else {},
        "attacks": [],
        "skills": skills.to_dict(),
        "resistances": {},
        "saves": saves.to_dict(),
        "ac": sheet.ac,
        "max_hp": sheet.max_hp,
        "hp": pc.hp,
        "temp_hp": sheet.temp_hp,
        "cvars": {},
        "overrides": {},
        "consumables": [
            {"name": c.name, "value": c.value, "minv": "0", "maxv": str(c.maximum)} for c in sheet.counters
        ],
        "death_saves": {"successes": sheet.successes, "fails": sheet.fails},
        "spellbook": book,
        "coinpurse": sheet.coinpurse.dict(),
        "live": None,
        "race": None,
        "background": None,
    })


def _serialize(char: Character, source: Beyond | None) -> PC:
    data = char.to_dict()
    sheet = LocalSheet(
        beyond=source,
        name=data["name"],
        stats=data["stats"],
        proficiencies=[key for field in ("skills", "saves") for key, skill in data[field].items() if skill.get("prof")],
        ac=data["ac"],
        max_hp=data["max_hp"],
        temp_hp=data["temp_hp"],
        coinpurse=data["coinpurse"],
        slots=data["spellbook"]["slots"],
        max_slots=data["spellbook"]["max_slots"],
        counters=[dict(name=c["name"], value=c["value"], maximum=int(c["maxv"])) for c in data["consumables"]],
        **data["death_saves"],
    )
    pc = PC(character_id=data["upstream"], owner_id=int(data["owner"]), hp=data["hp"], sheet=sheet)
    # Refuse lossy export, including new integration settings or unsupported automation.
    if _load(pc, sheet).to_dict() != data:
        raise Unsupported()
    return pc


def import_local(pc: PC) -> PC:
    pc = PC.parse_obj(pc.dict())
    if pc.staged is None:
        raise Unsupported()
    return _serialize(_load(pc, pc.staged), pc.staged.beyond)


class CombatSnapshot(Record):
    scope: Scope
    rules: Rules
    revision: Revision
    data: dict


class SparringActor:
    _char: StatBlock

    def attack(self, *, spell: bool, poisoned: bool) -> tuple[Roll, tuple[int, ...]]:
        result = d20.roll("2d20kl1" if poisoned else "1d20")
        stats = self._char.stats
        bonus = stats.prof_bonus + stats.get_mod("int" if spell else "dex")
        return Roll(roll_id="attack", total=result.total + bonus), tuple(
            die.number for die in d20.utils.leftmost(result.expr).values
        )

    def damage_roll(self, kind: str, critical: bool) -> tuple[Roll, tuple[int, ...]]:
        if kind not in ("melee", "arc", "lightning"):
            raise Unsupported()
        result = d20.roll("2d8" if critical else "1d8")
        bonus = self._char.stats.get_mod("dex") if kind == "melee" else 0
        return Roll(roll_id=kind, total=max(0, result.total + bonus)), tuple(
            d.number for d in d20.utils.leftmost(result.expr).values
        )

    def take_damage(self, amount: int, element: str, critical: bool, turns: Turns) -> int:
        self._char.modify_hp(-amount)
        return amount


class PatrolActor(SparringActor):
    """The patrol fixture grants a proficient finesse weapon and Dexterity 14."""

    def __init__(self, target):
        self._char = StatBlock(
            name=target.instance_id,
            stats=BaseStats(2, 10, 14, 10, 10, 10, 10),
            ac=target.ac,
            max_hp=target.hp,
            hp=target.hp,
        )

    @property
    def hp(self):
        return self._char.hp


class Detached(SparringActor):
    """An isolated working copy. Methods stage changes only, with no gameplay authorization implied."""

    def __init__(self, state: PlayerState):
        self._state = PlayerState.parse_obj(state.dict())
        pc = self._state.character
        if pc.sheet is None or (pc.sheet.beyond and pc.sheet.beyond.rules != state.rules):
            raise Unsupported()
        self._char = _load(pc, pc.sheet)
        self._combat = None
        self._caster = self._char

    def character(self) -> PC:
        return _serialize(self._char, self._state.character.sheet.beyond)

    def check_modifier(self, skill: str) -> int:
        """Base sheet modifier only. Never ignore combat effects when planning a check."""
        if self._combat is not None or skill not in SKILL_NAMES:
            raise Unsupported()
        return self._char.skills[skill].value

    def save_modifier(self, ability: str) -> int:
        if self._combat is not None or ability not in STAT_ABBREVIATIONS:
            raise Unsupported()
        return self._char.saves.get(ability).value

    def exploration(self, test: Check | Save, effects: tuple[Passive, ...]) -> tuple[Roll, tuple[int, ...]]:
        """Use Avrae's passive handling on a throwaway combatant, never native initiative."""
        test = type(test).parse_obj(test.dict())
        saving = isinstance(test, Save)
        key = test.ability if saving else test.skill
        if self._combat is not None:
            raise Unsupported()
        if effects:
            self.join(0)
        for effect in effects:
            effect = Passive.parse_obj(effect.dict())
            if effect.applies_to != key:
                raise Unsupported()
            prefix = "save" if saving else "check"
            passive = InitPassiveEffect(**{
                f"{prefix}_bonus": str(effect.bonus),
                f"{prefix}_adv": {key} if effect.advantage else set(),
                f"{prefix}_dis": {key} if effect.disadvantage else set(),
            })
            self._caster.add_effect(
                InitiativeEffect.new(self._combat, self._caster, effect.effect_id, duration=1, passive_effects=passive)
            )
        run = checkutils.run_save if saving else checkutils.run_check
        (result,) = run(key, self._caster, ParsedArguments.empty_args(), disnake.Embed()).rolls
        dice = d20.utils.leftmost(result.expr)
        if dice.size != 20:
            raise Unsupported()
        return Roll(roll_id=key, total=result.total), tuple(die.number for die in dice.values)

    def check(self, skill: str) -> Roll:
        if skill not in SKILL_NAMES:
            raise Unsupported()
        result = checkutils.run_check(skill, self._caster, ParsedArguments.empty_args(), disnake.Embed())
        return Roll(roll_id=skill, total=result.rolls[0].total)

    def save(self, ability: str) -> Roll:
        if ability not in STAT_ABBREVIATIONS:
            raise Unsupported()
        result = checkutils.run_save(ability, self._caster, ParsedArguments.empty_args(), disnake.Embed())
        return Roll(roll_id=ability, total=result.rolls[0].total)

    def spend_gold(self, amount: int) -> None:
        if type(amount) is not int or amount <= 0:
            raise Unsupported()
        self._char.coinpurse.update_currency(CoinsArgs(gp=-amount))

    def use_slot(self, level: int) -> None:
        if type(level) is not int or not 1 <= level <= 9:
            raise Unsupported()
        self._char.spellbook.use_slot(level)

    def use_counter(self, name: str) -> None:
        for counter in self._char.consumables:
            if counter.name == name:
                counter.set(counter.value - 1, strict=True)
                return
        raise Unsupported()

    async def temp_hp(self, sides: int) -> Roll:
        """Single synthetic, self-targeted automation. No supplied effects, PM nodes or nested casts."""
        if type(sides) is not int or sides not in (4, 6, 8, 10, 12):
            raise Unsupported()
        effect = {"type": "temphp", "amount": f"1d{sides}"}
        automation = Automation.from_data([{"type": "target", "target": "self", "effects": [effect]}])
        result = await automation.run(
            None, disnake.Embed(), self._caster, [], ParsedArguments.empty_args(), self._combat
        )
        return Roll(roll_id="temphp", total=result.children[0].results[0].results[0].amount)

    def join(self, initiative: int) -> None:
        if self._combat is not None or type(initiative) is not int or not -100 <= initiative <= 100:
            raise Unsupported()
        self._combat = Combat.new(str(self._state.scope.channel_id), 0, 0, CombatOptions(), None)
        self._link(initiative)

    def _link(self, initiative: int) -> None:
        self._caster = PlayerCombatant.from_character(
            self._char, None, self._combat, self._state.character.owner_id, initiative, True
        )
        self._combat.add_combatant(self._caster)

    def ward(self) -> None:
        if self._combat is None:
            raise Unsupported()
        effect = InitiativeEffect.new(
            self._combat, self._caster, "Ward", duration=2, passive_effects=InitPassiveEffect(save_bonus="2")
        )
        self._caster.add_effect(effect)

    def combat(self) -> CombatSnapshot:
        if self._combat is None:
            raise Unsupported()
        state = self._state
        return CombatSnapshot(
            scope=state.scope, rules=state.rules, revision=state.revision, data=deepcopy(self._combat.to_dict())
        )

    @classmethod
    def restore(cls, state: PlayerState, snapshot: CombatSnapshot) -> "Detached":
        """Rebuild only the supported native shape. Never run native PC lookup, even on malformed input."""
        stage = cls(state)
        snapshot = CombatSnapshot.parse_obj(snapshot.dict())
        if (snapshot.scope, snapshot.rules, snapshot.revision) != (state.scope, state.rules, state.revision):
            raise Unsupported()
        try:
            raw = snapshot.data
            (player,) = raw["combatants"]
            stage.join(player["init"])
            stage._caster.id = str(UUID(player["id"]))
            if player["effects"]:
                (effect,) = player["effects"]
                stage.ward()
                stage._caster.get_effect("Ward").id = str(UUID(effect["id"]))
            # Exact canonical comparison includes controller, owner, PC, channel, effect payload and types.
            if json.dumps(stage.combat().data, sort_keys=True) != json.dumps(raw, sort_keys=True):
                raise Unsupported()
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise Unsupported() from exc

        # Native loaders mutate their inputs. Deserialize only the checked header and passive effect.
        stage._combat = Combat.from_dict_sync({**deepcopy(raw), "combatants": []}, None)
        stage._link(player["init"])
        stage._caster.id = player["id"]
        for effect in player["effects"]:
            stage._caster.add_effect(InitiativeEffect.from_dict(deepcopy(effect), stage._combat, stage._caster))
        return stage

    def combat_modifier(self, effect: Cast | Attack) -> int:
        stats = self._char.stats
        if isinstance(effect, Cast):
            return 8 + stats.prof_bonus + stats.get_mod("int")
        return stats.prof_bonus + stats.get_mod("dex")

    async def automate(self, attempt: Attempt) -> CombatEntry:
        """Closed effect graphs only. No command flags, callbacks, private combatants or global lookup."""
        if attempt.definition.interrupts:
            raise Unsupported()
        return await self._graph(attempt)

    async def paid_blast(self, attempt: Attempt) -> CombatEntry:
        """Only the suspended cast continuation. The checkpoint owns all costs."""
        if attempt.definition.interrupts != ("pre_cast",) or not isinstance(attempt.definition.resolution, Cast):
            raise Unsupported()
        return await self._graph(attempt)

    def take_damage(self, amount: int, element: str, critical: bool, turns: Turns) -> int:
        """Apply one typed source. Temporary HP never reduces the concentration DC."""
        if type(amount) is not int or amount < 0 or element not in ("fire", "lightning", "piercing", "force"):
            raise Unsupported()
        pc = self._state.character.character_id
        char = self._char
        saves = char.death_saves
        defenses = Resistances.from_dict({
            field: [
                e.element for e in turns.events if isinstance(e, Affinity) and e.character_id == pc and e.kind == kind
            ]
            for field, kind in (("resist", "resist"), ("immune", "immune"), ("vuln", "vulnerable"))
        })
        if saves.is_dead() or defenses.is_immune(element):
            return 0
        if defenses.is_resistant(element):
            amount //= 2
        if defenses.is_vulnerable(element):
            amount *= 2
        if not amount:
            return 0
        prior = char.hp
        overflow = amount - char.temp_hp - prior
        char.modify_hp(-amount)
        if not isinstance(turns.reactions, Effects):
            return amount
        if not prior and saves.is_stable():
            saves.reset()
        if overflow >= char.max_hp:
            saves.fail(3)
        elif not prior:
            saves.fail(2 if critical else 1)
        return amount

    def restore_hp(self, amount: int, *, temporary: bool) -> None:
        if type(amount) is not int or not 1 <= amount <= 200:
            raise Unsupported()
        char = self._char
        if char.death_saves.is_dead():
            return
        if temporary:
            # This synthetic buffer is only granted to an unbuffered recipient.
            if not char.temp_hp:
                char.temp_hp = amount
        else:
            char.modify_hp(amount, overflow=False)

    def effect_roll(self, key: str, turns: Turns) -> tuple[Roll, tuple[int, ...]]:
        pc = self._state.character.character_id
        if key not in ("con", "concentration", "perception", "death") or self._combat:
            raise Unsupported()
        saves = self._char.death_saves
        if key == "death" and (self._char.hp or saves.is_dead() or saves.is_stable()):
            raise Unsupported()
        check = key == "perception"
        focus = turns.has(pc, "focus")
        poisoned = check and turns.has(pc, "poisoned")
        if focus or poisoned:
            self.join(0)
            passive = InitPassiveEffect(
                save_bonus="2" if focus else None,
                check_bonus="2" if focus else None,
                check_dis={"perception"} if poisoned else set(),
            )
            self._caster.add_effect(
                InitiativeEffect.new(self._combat, self._caster, "Boundary", duration=1, passive_effects=passive)
            )
        run = checkutils.run_check if check else checkutils.run_save
        ability = "con" if key == "concentration" else key
        (result,) = run(ability, self._caster, ParsedArguments.empty_args(), disnake.Embed()).rolls
        faces = tuple(d.number for d in d20.utils.leftmost(result.expr).values)
        if key == "death":
            (face,) = faces
            if face == 20:
                self._char.modify_hp(1)
            elif face == 1 or result.total < 10:
                saves.fail(2 if face == 1 else 1)
            else:
                saves.succeed()
                if saves.is_stable():
                    saves.fails = 0
        return Roll(roll_id=key, total=result.total), faces

    async def _graph(self, attempt: Attempt) -> CombatEntry:
        effect = attempt.definition.resolution
        state = self._state
        if (
            self._combat is not None
            or state.pending
            or attempt.scope != state.scope
            or attempt.rules != state.rules
            or attempt.definition.rules != state.rules
            or attempt.revision != state.revision
            or attempt.actor_id != state.character.owner_id
            or attempt.character_id != state.character.character_id
            or not supported(attempt.definition, attempt.request)
            or self.combat_modifier(effect) != attempt.dc_or_bonus
            or not attempt.affected
        ):
            raise Unsupported()
        targets = []
        for i, npc in enumerate(attempt.affected):
            bonus = attempt.geometry.bonus(attempt.definition, i) if attempt.geometry else 0
            defenses = npc.defenses()
            if defenses is None:
                raise Unsupported()
            block = StatBlock(
                name=npc.instance_id,
                ac=npc.ac + bonus if isinstance(effect, Attack) else npc.ac,
                max_hp=npc.hp,
                hp=npc.hp,
                resistances=Resistances.from_dict(defenses),
            )
            block.saves.update({"dexteritySave": npc.dex_save + bonus if isinstance(effect, Cast) else npc.dex_save})
            targets.append(block)

        casting = isinstance(effect, Cast)
        if casting:
            if not attempt.definition.interrupts:
                self.use_slot(effect.level)
            graph = [{"type": "roll", "name": "blast", "dice": "8d6"}]
            action = {
                "type": "save",
                "stat": "dex",
                "dc": str(attempt.dc_or_bonus),
                "fail": [{"type": "damage", "damage": "{blast} [fire]"}],
                "success": [{"type": "damage", "damage": "({blast}//2) [fire]"}],
            }
        elif isinstance(effect, Attack):
            self.use_counter(effect.counter)
            graph = []
            action = {
                "type": "attack",
                "attackBonus": str(attempt.dc_or_bonus),
                "hit": [{"type": "damage", "damage": "1d8 [lightning]"}],
                "miss": [],
            }
        else:
            raise Unsupported()
        graph.append({"type": "target", "target": "all", "effects": [action]})
        result = await Automation.from_data(graph).run(
            None, disnake.Embed(), self._char, targets, ParsedArguments.empty_args()
        )
        rolls, faces, impacts = [], [], []

        def record(key, rolled, sides):
            dice = d20.utils.leftmost(rolled.expr)
            if dice.size != sides:
                raise Unsupported()
            values = tuple(die.number for die in dice.values)
            faces.append(values)
            # Avrae applies resistance in-place. Journal raw damage dice separately from HP changes.
            rolls.append(Roll(roll_id=key, total=rolled.total if sides == 20 else sum(values)))

        if casting:
            record("fire", result.children[0].roll, 6)
        for i, (block, iteration) in enumerate(zip(targets, result.children[-1].results, strict=True)):
            (test,) = iteration.results
            if casting:
                record(f"save:{i}", test.save_roll, 20)
                outcome = "saved" if test.did_save else "failed"
            else:
                record("attack", test.to_hit_roll, 20)
                outcome = "critical" if test.did_crit else "hit" if test.did_hit else "miss"
            damage = 0
            if outcome != "miss":
                (hit,) = test.children
                damage = hit.damage
                if not casting:
                    record("lightning", hit.damage_roll, 8)
            impacts.append(Impact(instance_id=block.name, outcome=outcome, damage=damage, hp=block.hp))
        return CombatEntry(**attempt.dict(exclude={"rolls"}), rolls=rolls, faces=faces, impacts=impacts)


def advance(state: PlayerState, turns: Turns, roster: tuple[PlayerState, ...]) -> tuple[int, int, set[str]]:
    """Restore the pinned Avrae cursor and linked PCs without native IDs, lookups, caches or commits."""

    turns = Turns.parse_obj(turns.dict())
    if (
        len(roster) != len(turns.order)
        or authorize_turn(state, turns) != turns.active
        or roster[turns.current] != state
    ):
        raise Unsupported()
    # The host supplies resolved initiative ties. Re-sorting by live modifiers after a refresh would change order.
    linked = []
    combat = Combat(
        str(state.scope.channel_id),
        0,
        0,
        CombatOptions(),
        None,
        combatants=linked,
        round_num=turns.round_num,
        turn_num=turns.active.initiative,
        current_index=turns.current,
    )
    for index, (seat, player) in enumerate(zip(turns.order, roster, strict=True)):
        if authorize_turn(player, turns) != seat or player.revision != state.revision:
            raise Unsupported()
        char = Detached(player)._char
        member = PlayerCombatant.from_character(char, None, combat, seat.owner_id, seat.initiative, True)
        member.index = index
        linked.append(member)
    for event in sorted(turns.events, key=lambda e: e.priority):
        member = next(c for c in linked if c.character_id == event.character_id)
        member.add_effect(
            InitiativeEffect(
                combat,
                member,
                event.event_id,
                event.event_id,
                end_round=event.round_num,
                end_on_turn_end=event.boundary == "end",
            )
        )
    combat.advance_turn()
    remaining = {effect.id for member in linked for effect in member.get_effects()}
    return combat.round_num, combat.index, {e.event_id for e in turns.events} - remaining
