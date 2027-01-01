"""Private, bounded setup responses. Never render body text, arbitrary titles or supplied instructions."""

from collections import Counter
import re
import time

import disnake

from ai_dm.content_review import digest
from ai_dm.database.review import Review
from ai_dm.map_delivery import routed
from ai_dm.permissions import Actor, Denied
from ai_dm.private import DENIAL, defer_component, private_reply

PAGE_SIZE = 5
HELP = (
    "After private extraction, use `review synthetic JOB` or `review synthetic JOB page 2`. "
    "Select by section, e.g. `review synthetic JOB 1=burst/8d6/pre_cast 2=conduit/1d8/hit`. "
    "To propose a numeric correction use `correct synthetic JOB REV 2.charges=3`. "
    "Only use synthetic examples you may share with Discord."
)
MECHANICS = {
    "burst": "aim · 20ft fire · Dex half · slot 3",
    "conduit": "friend · 60ft lightning · hand attuned · −1 charge · +1 same R2 start",
    "sentry": "aim · after/press same · aware aggressive · speed 10 reach 5 Dex save +3",
    "house": "shelf Investigation 5ft",
    "general": "shelf Investigation 5ft",
    "supplement": "shelf Investigation 5ft",
}


def _fact(value: int | None) -> str:
    return "?" if value is None else str(value)


def _line(report, row, choice=None, trial=None):
    title = row.name if row.name and re.fullmatch(r"[A-Za-z][A-Za-z0-9 ]{0,63}", row.name) else "(see private CLI)"
    problem = report.problems[row.section - 1]
    facts = " ".join(f"{k}={_fact(v)}" for k, v in row.facts.dict(exclude={"kind"}).items())
    text = f"#{row.section} p{row.page or '-'}/L{row.line or '-'} {row.facts.kind} `{title}` {facts}"
    if row.dependencies:
        ids = {r.candidate_id: r.section for r in report.rows}
        text += " needs " + ",".join(str(ids[d]) for d in row.dependencies)
    if problem:
        text += " · rejected: extraction conflict" if problem == "rejected: conflict" else f" · {problem}"
        if row.warnings:
            text += " · " + ", ".join(row.warnings[:3])
            if len(row.warnings) > 3:
                text += f" (+{len(row.warnings)-3})"
    else:
        text += f" · validated · {choice.profile}/{choice.dice}/{choice.timing}"
        if trial:
            text += f" · {MECHANICS[choice.profile]} · test {trial.outcome} {trial.amount}"
            if trial.remaining is not None:
                text += f" → {trial.remaining}"
    return text


def render(review: Review, manifest="empty") -> str:
    prepared, request = review.snapshot, review.request
    report, job = prepared.report, prepared.job
    counts = Counter(p.split(":")[0] if p else "validated" for p in report.problems)
    lines = [
        f"Private · synthetic {job.declaration.edition} · job `{request.job_id}` · revision {prepared.revision}",
        f"Owner only · local-processing · source SHA-256 `{job.sha256}`",
        f"Job totals · {len(report.rows)} records · {counts['validated']} validated · {counts['rejected']} rejected"
        f" · {counts['unsupported']} unsupported · {counts['unselected']} unselected",
        f"Rejected rows with conflicts · extraction {report.problems.count('rejected: conflict')}"
        f" · profile {report.problems.count('rejected: profile conflict')}",
    ]
    if prepared.correction:
        change = prepared.correction
        lines.append(_line(report, report.rows[change.edit.section - 1]))
        lines.append(
            f"Correct {change.edit.field} from {_fact(getattr(change.before.facts, change.edit.field))}"
            f" to {change.edit.value} in a new revision. Review again before approval."
        )
    elif request.choices:
        for choice in request.choices:
            trial = report.trials[choice.section - 1]
            lines.append(_line(report, report.rows[choice.section - 1], choice, trial))
        if not report.selection:
            lines.append("Selection blocked. Include every dependency and explicitly reselect only valid records.")
        else:
            lines.append("Complete selection above · synthetic-v1 · meadow patrol or shelf checks · host visibility.")
    else:
        start = (request.page - 1) * PAGE_SIZE
        if start >= len(report.rows):
            raise Denied()
        lines.append(f"Page {request.page}/{(len(report.rows)+PAGE_SIZE-1)//PAGE_SIZE} · profiles require host input.")
        end = start + PAGE_SIZE
        lines.extend(_line(report, row) for row in report.rows[start:end])
        if len("\n".join(lines)) < 1580:
            lines.append(HELP)
    if prepared.payload:
        lines.append(f"Decision SHA-256 `{digest(prepared.payload)}`")
    if prepared.receipt:
        included = manifest != "empty" and any(b.version == prepared.receipt.digest for b in manifest.books)
        status = "in manifest · check exclusions" if included else "not active"
        lines.append(f"Approved · {status}. See `releases synthetic`. No gameplay change.")
    elif prepared.payload:
        lines.append("Not approved · not active. Confirm within two minutes or cancel.")
    else:
        lines.append("No approval requested · not active.")
    message = "\n".join(lines)
    if len(message.encode("utf-16-le")) > 4000:
        raise Denied()  # No truncated approvals.
    return message


async def open_review(interaction, service, grant, number, instruction, manifest):
    content = service.configuration.content
    review = await content.prepare(grant.actor, grant, number, instruction)
    message = render(review, manifest)
    options = {}
    if review.snapshot.payload and not review.snapshot.receipt:
        options["view"] = ContentView(service, review)
    if await service.dispatch(grant.actor, "setup") != grant:
        raise Denied()
    await content.verify_display(grant.actor, grant, review)
    if not routed(interaction, grant.actor, number):
        raise Denied()
    if await private_reply(interaction, message, **options) and options:
        content.delivered(review)


class ContentView(disnake.ui.View):
    def __init__(self, service, review, *, label=None):
        super().__init__(timeout=120)
        self.service = service
        self.review = review
        self.used = False
        self._add(label or ("Save correction" if review.snapshot.correction else "Approve selection"), True)
        self._add("Cancel", False)

    def _add(self, label, confirm):
        button = disnake.ui.Button(
            label=label, style=disnake.ButtonStyle.primary if confirm else disnake.ButtonStyle.secondary
        )
        key = button.custom_id

        async def click(interaction):
            try:
                await self._handle(interaction, key, confirm)
            except Exception:
                await private_reply(interaction, DENIAL)

        button.callback = click
        self.add_item(button)

    async def _handle(self, interaction, key, confirm):
        review, number = self.review, interaction.id
        grant, actor = review.grant, Actor.from_interaction(interaction)

        def check():
            if (
                not routed(interaction, grant.actor, number)
                or number == review.interaction
                or interaction.data.custom_id != key
                or time.monotonic() >= review.deadline
                or self.is_finished()
                or self.used
            ):
                raise Denied()

        check()
        await defer_component(interaction)
        if await self.service.dispatch(actor, "setup") != grant:
            raise Denied()
        check()
        self.used = True
        message = await self.finish(actor, grant, number, review, confirm)
        if not routed(interaction, actor, number) or interaction.data.custom_id != key:
            raise Denied()
        await private_reply(interaction, message)

    async def finish(self, actor, grant, number, review, confirm):
        content = self.service.configuration.content
        receipt = await content.finish(actor, grant, number, review, confirm=confirm)
        self.stop()
        if await self.service.dispatch(actor, "setup") != grant:
            raise Denied()
        message = "Review cancelled."
        if receipt:
            await content.verify_receipt(actor, grant, review, receipt)
            status = (
                "Approved" if receipt.operation == "approved" else f"Correction saved at revision {receipt.revision}"
            )
            message = f"{status} · not active. No gameplay change. SHA-256 `{receipt.digest}`"
        return message
