"""Closed translation of trusted synthetic release snapshots. No intake, approval or activation API."""

from hashlib import sha256
import re
from typing import Literal

from pydantic import Field, StrictBool, conint, constr, root_validator

from ai_dm import extraction
from ai_dm.database.models import Activation, DiscordId, Identifier, Record, Rules, Scope
from ai_dm.ingestion import Digest
from ai_dm.initiative import Affinity, Effects, Order, Pulse, Timed
from ai_dm.intent import Invocation, invocation_key
from ai_dm.inventory import Item
from ai_dm.permissions import Denied
from ai_dm.rules import Attack, Cast, Catalog, Definition, Manifest, Source
from ai_dm.source_volume import object_key


class Burst(Record):
    """The two edition-specific M3 area graphs. No user-defined dice, DC, code or references."""

    kind: Literal["burst"]
    effect: Literal["fireball-v1", "fireball-2024-v1"]
    window: Literal["pre_cast"]
    target: Identifier


ResourceName = constr(strict=True, regex=r"^[A-Za-z][A-Za-z0-9_-]{0,63}\Z")


class Conduit(Record):
    kind: Literal["conduit"]
    effect: Literal["lightning-d8-v1"]
    window: Literal["hit"]
    target: Identifier
    slot: Identifier
    attunement: StrictBool
    counter: ResourceName | None = Field(...)
    recharge: Timed
    restore: conint(strict=True, ge=1, le=9999)


class Sentry(Record):
    """Patrol attack, defenses and an independent, already-laid trap, if explicitly specified."""

    kind: Literal["sentry"]
    effect: Literal["patrol-finesse-v1"]
    order: Order
    reach: conint(strict=True, ge=5, le=5)
    dex_save: conint(strict=True, ge=-10, le=30)
    resist: tuple[Literal["fire", "lightning"], ...]
    hazard: Pulse | None = Field(...)
    affinity: Affinity | None = Field(...)


class Recipe(Record):
    candidate: extraction.Candidate
    effect: Burst | Conduit | Sentry = Field(discriminator="kind")

    @property
    def key(self):
        return invocation_key(self.candidate.name)

    def creature(self):
        """Construct a fresh, detached patrol combatant at trusted provisioning only."""
        from ai_dm.combat import Target

        effect = self.effect
        if not isinstance(effect, Sentry):
            raise Denied()
        return Target(
            instance_id=effect.order.npc,
            from_center=None,
            eligible=True,
            hp=self.candidate.facts.hp,
            ac=self.candidate.facts.ac,
            dex_save=effect.dex_save,
            resist=effect.resist,
            effects=(),
        )

    @property
    def events(self):
        if isinstance(self.effect, Conduit):
            return (self.effect.recharge,)
        if isinstance(self.effect, Sentry):
            return tuple(e for e in (self.effect.hazard, self.effect.affinity) if e)
        return ()

    @root_validator(skip_on_failure=True)
    def covered(cls, values):
        row, effect = values["candidate"], values["effect"]
        facts = row.facts
        if (
            row.status != "candidate"
            or row.warnings
            or row.requires
            or row.dependencies
            or not row.page
            or not row.line
            or not row.name
            or not re.fullmatch(r"[A-Za-z]{1,20}(?: [A-Za-z]{1,20}){0,2}", row.name)
            or row.name_key in ("fireball", "spark lance", "shield", "counterspell", "arc bolt")
        ):
            raise ValueError("Reference only or ambiguous")
        if isinstance(effect, Burst):
            valid = isinstance(facts, extraction.Spell) and facts.level == 3 and facts.range_ft == 150
        elif isinstance(effect, Conduit):
            valid = (
                isinstance(facts, extraction.Item)
                and facts.charges
                and effect.restore <= facts.charges
                and effect.recharge.kind == "marker"
                and effect.recharge.boundary == "start"
            )
        else:
            valid = (
                isinstance(facts, extraction.Creature)
                and facts.hp
                and facts.ac
                and len(set(effect.resist)) == len(effect.resist)
                and (not effect.affinity or effect.affinity.boundary == "start")
                and (not effect.hazard or (effect.hazard.kind == "hazard" and effect.hazard.boundary == "start"))
            )
        if not valid:
            raise ValueError("Unsupported or incomplete profile")
        return values


JobId = constr(strict=True, regex=r"^[0-9a-f]{32}\Z")


class Package(Record):
    """Private evidence from one synthetic M4.3 report plus separately authored mechanics."""

    scope: Scope
    rules: Rules
    encounter_id: Identifier
    host: DiscordId
    job_id: JobId
    source_ref: Identifier
    sha256: Digest
    binding: Digest
    parser: conint(strict=True, ge=1, le=1)
    recipes: tuple[Recipe, ...]

    @property
    def digest(self) -> str:
        return sha256(self.json(sort_keys=True).encode()).hexdigest()

    @root_validator(skip_on_failure=True)
    def closed(cls, v):
        recipes = v["recipes"]
        if not 1 <= len(recipes) <= 8 or len({r.key for r in recipes}) != len(recipes):
            raise ValueError("Missing or conflicting recipes")
        rows = [r.candidate for r in recipes]
        if len({r.candidate_id for r in rows}) != len(rows) or extraction.resolve(rows.copy(), set()) != tuple(rows):
            raise ValueError("Conflicting candidates")
        identity = object_key(v["scope"], v["host"], v["sha256"])
        edition = v["rules"].edition
        for recipe in recipes:
            row, effect = recipe.candidate, recipe.effect
            expected = extraction.candidate_id(identity, edition, row.section)
            if v["parser"] != extraction.VERSION or expected != row.candidate_id:
                raise ValueError("Stale source binding")
            if isinstance(effect, Burst) and effect.effect != (
                "fireball-v1" if edition == "2014" else "fireball-2024-v1"
            ):
                raise ValueError("Incompatible burst")
        return v

    def definition(self, recipe: Recipe, *, burst_target: Literal["goblin", "npc"] = "goblin") -> Definition:
        """Compile the closed shape for rehearsal or a pinned release. Grants no authority."""
        if recipe not in self.recipes:
            raise Denied()
        effect, row = recipe.effect, recipe.candidate
        if isinstance(effect, Burst):
            resolution = Cast(
                kind="cast", spell_id=recipe.key, level=row.facts.level, cost_at="pre_cast", effect_id=effect.effect
            )
        elif isinstance(effect, Conduit):
            resolution = Attack(
                kind="attack",
                attack_id=recipe.key,
                counter=effect.counter or "inventory",
                cost_at="pre_action",
                effect_id=effect.effect,
            )
        else:
            raise Denied()
        return Definition(
            rules=self.rules,
            definition_id=row.candidate_id,
            version=self.digest,
            source_id=self.sha256,
            locator=row.candidate_id,
            approval_id=self.digest,
            target=burst_target if isinstance(effect, Burst) else "partner",
            instance_id=effect.target,
            max_distance=row.facts.range_ft if isinstance(effect, Burst) else 60,
            timing="action",
            layer="specific",
            resolution=resolution,
            interrupts=(effect.window,),
        )


class Approved(Record):
    """The campaign independently pins the active manifest. Legacy fixtures keep their original shape."""

    package: Package
    approved_digest: Digest
    active_digest: Digest
    origin: Literal["synthetic-fixture-v1"] | Activation

    @root_validator(skip_on_failure=True)
    def pinned(cls, v):
        active, package = v["origin"], v["package"]
        if isinstance(active, Activation):
            book = active.automation
            if (
                not book
                or book.source != package.sha256
                or book.package != package.digest
                or book.version != v["approved_digest"]
                or active.rules.release_id != v["active_digest"]
                or (active.scope, active.host, active.edition) != (package.scope, package.host, package.rules.edition)
            ):
                raise ValueError("Unbound publication")
        elif package.digest != v["approved_digest"] or v["active_digest"] != v["approved_digest"]:
            raise ValueError("Unapproved or inactive package")
        return v

    @property
    def rules(self) -> Rules:
        return self.origin.rules if isinstance(self.origin, Activation) else self.package.rules

    @property
    def enabled(self) -> tuple[Recipe, ...]:
        if isinstance(self.origin, Activation):
            excluded = self.origin.automation.exclude
            return tuple(r for r in self.package.recipes if r.candidate.section not in excluded)
        return self.package.recipes

    def lookup(self, request: Invocation) -> Recipe | None:
        kind = Burst if request.spell_id else Conduit
        return next((r for r in self.enabled if r.key == request.key and isinstance(r.effect, kind)), None)

    def matches(self, recipe: Recipe, item: Item) -> bool:
        effect = recipe.effect
        return (
            isinstance(effect, Conduit)
            and item.kind == "gear"
            and not item.offered
            and item.scope == self.package.scope
            and recipe in self.enabled
            and item.rules.edition == self.rules.edition
            and (isinstance(self.origin, Activation) or item.rules == self.package.rules)
            and item.definition_id == recipe.candidate.candidate_id
            and item.version == self.package.digest
            and item.slot == effect.slot
            and item.attunable == effect.attunement
            and item.max_charges == recipe.candidate.facts.charges
        )

    def definition(self, recipe: Recipe, *, burst_target: Literal["goblin", "npc"] = "goblin") -> Definition:
        if recipe not in self.enabled:
            raise Denied()
        return self.package.definition(recipe, burst_target=burst_target).copy(update={"rules": self.rules})

    def bound_definition(self, recipe: Recipe, manifest: Manifest) -> Definition:
        if not isinstance(manifest, Catalog):
            return self.definition(recipe)
        row = next((d for d in manifest.definitions if d.definition_id == recipe.candidate.candidate_id), None)
        # The catalog supplies the target kind. The package still pins the exact instance and effect.
        expected = self.definition(recipe, burst_target="npc" if row and row.target == "npc" else "goblin")
        if (
            not row
            or row.dict(include=set(Definition.__fields__)) != expected.dict()
            or row.page != recipe.candidate.page
            or row.title != recipe.candidate.name
        ):
            raise Denied()
        return row

    def extend(self, manifest: Manifest) -> Manifest:
        """Compile into ordinary rules so approved house overrides and ties cannot be bypassed."""
        source = Source(
            rules=self.rules,
            source_id=self.package.sha256,
            origin="synthetic",
            locators=tuple(r.candidate.candidate_id for r in self.enabled),
        )
        if isinstance(manifest, Catalog):
            # The approved catalog must already cite the exact package, including creature/event dependencies.
            bound = next((s for s in manifest.sources if s.source_id == source.source_id), None)
            if (
                not bound
                or bound.excluded
                or bound.revision != self.package.digest
                or bound.locators != source.locators
                or self.package.scope != manifest.scope
                or self.rules != manifest.rules
                or self.package.host != manifest.host
            ):
                raise Denied()
            for recipe in self.enabled:
                if not isinstance(recipe.effect, Sentry):
                    self.bound_definition(recipe, manifest)
            return manifest
        definitions = tuple(self.definition(r) for r in self.enabled if not isinstance(r.effect, Sentry))
        return Manifest(
            scope=manifest.scope,
            rules=manifest.rules,
            sources=(*manifest.sources, source),
            definitions=(*manifest.definitions, *definitions),
        )

    def validate_scene(self, encounter, *, opening=False):
        turns = encounter.turns
        if (
            not turns
            or not isinstance(turns.reactions, Effects)
            or not encounter.board()
            or self.package.scope != turns.scope
            or self.rules != turns.rules
            or self.package.encounter_id != encounter.encounter_id
        ):
            raise Denied()
        events = set()
        sentries = set()
        ids = [seat.character_id for seat in turns.order]
        for recipe in self.enabled:
            effect, facts = recipe.effect, recipe.candidate.facts
            if isinstance(effect, Sentry):
                npc = effect.order.npc
                target = next((t for t in encounter.targets if t.instance_id == npc), None)
                if (
                    npc in sentries
                    or not target
                    or target.hp > facts.hp
                    or (opening and target.hp != facts.hp)
                    or target.ac != facts.ac
                    or target.dex_save != effect.dex_save
                    or target.resist != effect.resist
                    or target.effects
                    or effect.order not in turns.reactions.orders
                    or not any(t.npc == npc and t.reach == effect.reach for t in encounter.grid.threats)
                ):
                    raise Denied()
                sentries.add(npc)
            for event in recipe.events:
                if event.event_id in events or event.character_id not in ids:
                    raise Denied()
                events.add(event.event_id)
                future = (event.round_num, ids.index(event.character_id), event.boundary == "end") > (
                    turns.round_num,
                    turns.current,
                    False,
                )
                present = next((t for t in turns.events if t.event_id == event.event_id), None)
                if (opening and not future) or present != (event if future else None):
                    raise Denied()


class Balance(Record):
    before: Item
    after: Item
    event: Timed | None = Field(...)

    @root_validator(skip_on_failure=True)
    def charge_only(cls, values):
        old, new = values["before"], values["after"]
        if old.offered or old.kind != "gear" or old.copy(update={"charges": new.charges}) != new:
            raise ValueError("Only an owned charge balance can change")
        if values["event"]:
            if new.charges <= old.charges:
                raise ValueError("Invalid recharge")
        elif not old.equipped or (old.attunable and not old.attuned) or old.charges != new.charges + 1:
            raise ValueError("Invalid spend")
        return values
