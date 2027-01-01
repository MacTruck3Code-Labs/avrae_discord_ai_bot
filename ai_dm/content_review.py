"""Owner-authored synthetic profiles over immutable, labelled extractions. No gameplay authority."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Literal

from pydantic import conint, constr, root_validator

from ai_dm.automation import JobId, Package, Recipe
from ai_dm.database.library import Job
from ai_dm.database.models import Record, Rules
from ai_dm.extraction import Candidate, MAX_RECORDS, VERSION, resolve
from ai_dm.ingestion import Digest
from ai_dm.permissions import Denied
from ai_dm.rehearsal import Trial, check_trial, effect_trial
from ai_dm.rules import Definition, Manifest, RuleTitle, Subject, select, Source

MAX_EDITS = 32
MAX_SELECTION = 5
Section = conint(strict=True, ge=1, le=MAX_RECORDS)
Token = constr(strict=True, regex=r"^[a-z0-9_-]{1,20}\Z")


def digest(record: Record) -> str:
    return sha256(record.json(sort_keys=True).encode()).hexdigest()


class Choice(Record):
    section: Section
    profile: Token
    dice: Token
    timing: Token


class Edit(Record):
    section: Section
    field: Literal["level", "range_ft", "hp", "ac", "charges", "dc"]
    value: conint(strict=True, ge=0, le=100000)


class Request(Record):
    job_id: JobId
    choices: tuple[Choice, ...] = ()
    page: Section = 1
    edit: Edit | None = None
    revision: conint(strict=True, ge=0, lt=MAX_EDITS) | None = None

    @root_validator(skip_on_failure=True)
    def disjoint(cls, values):
        sections = tuple(c.section for c in values["choices"])
        if (
            (values["edit"] is None) != (values["revision"] is None)
            or (sections and values["edit"])
            or ((sections or values["edit"]) and values["page"] != 1)
            or len(sections) > MAX_SELECTION
            or sections != tuple(sorted(set(sections)))
        ):
            raise ValueError("Invalid selection")
        return values


def parse(text: str) -> Request:
    """Explicit setup grammar. No inferred profiles or corrections from uploaded prose."""
    if type(text) is not str or len(text) > 512 or not text.isascii():
        raise Denied()
    operation, origin, job, *args = text.split()
    if origin != "synthetic":
        raise Denied()
    if operation == "correct":
        revision, change = args
        match = re.fullmatch(r"([1-9][0-9]{0,2})\.([a-z_]+)=([0-9]{1,6})", change)
        if not match or not re.fullmatch(r"0|[1-9][0-9]?", revision):
            raise Denied()
        edit = Edit(section=int(match[1]), field=match[2], value=int(match[3]))
        return Request(job_id=job, edit=edit, revision=int(revision))
    if operation != "review":
        raise Denied()
    if len(args) == 2 and args[0] == "page" and re.fullmatch(r"[1-9][0-9]{0,2}", args[1]):
        return Request(job_id=job, page=int(args[1]))
    choices = []
    for arg in args:
        match = re.fullmatch(r"([1-9][0-9]{0,2})=([^/]+)/([^/]+)/([^/]+)", arg)
        if not match:
            raise Denied()
        choices.append(Choice(section=int(match[1]), profile=match[2], dice=match[3], timing=match[4]))
    return Request(job_id=job, choices=sorted(choices, key=lambda c: c.section))


class Correction(Record):
    parent: Digest
    edit: Edit
    before: Candidate
    after: Candidate


def correct(records: tuple[Candidate, ...], parent: str, edit: Edit) -> Correction:
    if edit.section > len(records):
        raise Denied()
    row = records[edit.section - 1]
    field = edit.field
    if (
        not row.page
        or not row.line
        or not hasattr(row.facts, field)
        or getattr(row.facts, field) == edit.value
        or f"duplicate_{field}" in row.warnings
    ):
        raise Denied()
    facts = type(row.facts)(**{**row.facts.dict(), field: edit.value})
    flags = tuple(w for w in row.warnings if w not in {f"missing_{field}", f"invalid_{field}"})
    after = row.copy(update=dict(facts=facts, warnings=flags)).warn()
    return Correction(parent=parent, edit=edit, before=row, after=after)


def revise(records: tuple[Candidate, ...], correction: Correction) -> tuple[Candidate, ...]:
    rows = list(records)
    rows[correction.edit.section - 1] = correction.after
    # Only this derived warning can heal transitively after correcting a fact.
    for i, row in enumerate(rows):
        flags = tuple(w for w in row.warnings if w != "blocked_dependency")
        rows[i] = row.copy(update=dict(warnings=flags)).warn()
    return resolve(rows, set())


class Proposal(Record):
    """The revision binds all prior edits. Original and effective selected rows preserve the exact dependency graph."""

    job_id: JobId
    job: Job
    binding: Digest
    revision: Digest
    parser: conint(strict=True, ge=1, le=1)
    policy: Literal["synthetic-v1"] = "synthetic-v1"
    visibility: Literal["host"] = "host"
    choices: tuple[Choice, ...]
    originals: tuple[Candidate, ...]
    records: tuple[Candidate, ...]


class Selection(Record):
    proposal: Proposal
    rules: Rules
    package: Package | None
    checks: tuple[Definition, ...]
    trials: tuple[Trial, ...]


@dataclass(frozen=True)
class Report:
    rows: tuple[Candidate, ...]
    problems: tuple[str | None, ...]
    selection: Selection | None
    trials: tuple[Trial | None, ...]


# Exact contracts, not expressions evaluated by the bot. The host must name all three parts.
PROFILES = {
    "burst": ("spell", "8d6", "pre_cast"),
    "conduit": ("item", "1d8", "hit"),
    "sentry": ("creature", "1d8", "turn"),
    "general": ("rule", "1d20", "action"),
    "house": ("rule", "1d20", "action"),
    "supplement": ("rule", "1d20", "action"),
}


def _recipe(row, choice, edition):
    if choice.profile == "burst":
        effect = dict(
            kind="burst",
            target="aim",
            window="pre_cast",
            effect="fireball-v1" if edition == "2014" else "fireball-2024-v1",
        )
    elif choice.profile == "conduit":
        effect = dict(
            kind="conduit",
            target="friend",
            window="hit",
            effect="lightning-d8-v1",
            slot="hand",
            counter=None,
            attunement=True,
            restore=1,
            recharge=dict(
                event_id="spring", kind="marker", character_id="same", round_num=2, boundary="start", priority=1
            ),
        )
    else:
        effect = dict(
            kind="sentry",
            effect="patrol-finesse-v1",
            dex_save=3,
            reach=5,
            resist=(),
            hazard=None,
            affinity=None,
            order=dict(
                npc="aim", after="same", opponent="same", aware=True, speed=10, goal="press", tactic="aggressive"
            ),
        )
    return Recipe(candidate=row, effect=effect)


def _check(row, profile, job, rules):
    # The decision ID is reserved under the immutable proposal, not a grant or a catalog audit.
    return Definition(
        rules=rules,
        definition_id=row.candidate_id,
        version=rules.release_id,
        source_id=f"rules:{job.sha256}",
        locator=row.candidate_id,
        layer=profile,
        approval_id=f"{rules.release_id}:{row.section}" if profile != "general" else None,
        target="bookshelf",
        max_distance=5,
        timing="action",
        interrupts=(),
        resolution=dict(
            kind="check",
            skill="investigation",
            dc=dict(value=row.facts.dc, origin="authored", record_id=row.candidate_id),
        ),
    )


def _compile(proposal: Proposal) -> Selection:
    job = proposal.job
    rules = Rules(edition=job.declaration.edition, release_id=digest(proposal))
    checks, recipes = [], []
    for row, choice in zip(proposal.records, proposal.choices, strict=True):
        if row.facts.kind == "rule":
            checks.append(_check(row, choice.profile, job, rules))
        else:
            recipes.append(_recipe(row, choice, rules.edition))
    package = None
    if recipes:
        package = Package(
            rules=rules,
            scope=job.scope,
            host=job.owner_id,
            source_ref=job.declaration.source_ref,
            encounter_id="meadow",
            job_id=proposal.job_id,
            binding=proposal.binding,
            parser=proposal.parser,
            sha256=job.sha256,
            recipes=recipes,
        )
    if checks:
        source = Source(
            rules=rules, source_id=checks[0].source_id, origin="synthetic", locators=tuple(d.locator for d in checks)
        )
        manifest = Manifest(scope=job.scope, rules=rules, sources=[source], definitions=checks)
        subject = Subject(
            target="bookshelf",
            instance_id="shelf",
            eligible=True,
            visible=True,
            distance=5,
            discretionary_allowed=False,
        )
        if select(manifest, subject, None) is None:
            raise ValueError("Conflicting checks")
    results = {d.definition_id: check_trial(job.scope, d) for d in checks}
    results.update({r.candidate.candidate_id: effect_trial(package, r) for r in recipes})
    return Selection(
        proposal=proposal,
        rules=rules,
        package=package,
        checks=checks,
        trials=tuple(results[r.candidate_id] for r in proposal.records),
    )


def _problem(row, choice, edition):
    if row.status == "conflict":
        return "rejected: conflict"
    if row.status == "unsupported":
        return "unsupported: source"
    if row.status != "candidate" or row.warnings:
        return "rejected: incomplete"
    if not choice:
        return "unselected" if row.facts.kind in {"spell", "item", "creature", "rule"} else "unsupported: kind"
    profile = PROFILES.get(choice.profile)
    if not profile or row.facts.kind != profile[0]:
        return "unsupported: profile"
    if choice.dice != profile[1]:
        return "rejected: dice"
    if choice.timing != profile[2]:
        return "rejected: timing"
    if not row.page or not row.line or not row.name:
        return "rejected: evidence"
    if row.facts.kind == "rule":
        if not row.facts.dc or not re.fullmatch(RuleTitle.regex, row.name):
            return "rejected: title or DC"
    else:
        try:
            _recipe(row, choice, edition)
        except ValueError:
            return "unsupported: mechanics"
    return None


def validate(request, job, binding, revision, originals, rows) -> Report:
    choices = {c.section: c for c in request.choices}
    if any(i > len(rows) for i in choices):
        raise Denied()
    problems = {r.candidate_id: _problem(r, choices.get(r.section), job.declaration.edition) for r in rows}
    # One target for each patrol role/event, one winning definition per check layer.
    counts = Counter(c.profile for c in request.choices)
    chosen = tuple(rows[i - 1] for i in choices)
    for row in chosen:
        if counts[choices[row.section].profile] > 1 and not problems[row.candidate_id]:
            problems[row.candidate_id] = "rejected: profile conflict"
    # Every required edge must land inside this same valid selection, including transitive dependencies.
    for _ in chosen:
        for row in chosen:
            if not problems[row.candidate_id] and any(problems[dep] for dep in row.dependencies):
                problems[row.candidate_id] = "rejected: dependency"
    selection = None
    # Rehearse the valid subset for diagnostics, but issue a proposal only for an entirely valid explicit request.
    eligible = tuple(r for r in chosen if not problems[r.candidate_id])
    trials = {}
    if eligible:
        proposal = Proposal(
            job_id=request.job_id,
            job=job,
            binding=binding,
            revision=revision,
            parser=VERSION,
            choices=tuple(choices[r.section] for r in eligible),
            originals=tuple(originals[r.section - 1] for r in eligible),
            records=eligible,
        )
        try:
            checked = _compile(proposal)
            trials = {r.section: t for r, t in zip(eligible, checked.trials, strict=True)}
            if eligible == chosen:
                selection = checked
        except (ValueError, Denied):
            for row in eligible:
                problems[row.candidate_id] = "rejected: simulation"
    return Report(
        rows, tuple(problems[r.candidate_id] for r in rows), selection, tuple(trials.get(r.section) for r in rows)
    )
