"""Host-only release previews. No document text, arbitrary instructions, paths or rights references."""

from dataclasses import replace

from ai_dm.content_views import ContentView
from ai_dm.database.releases import Change, Protection, Publication, Review, Status
from ai_dm.map_delivery import routed
from ai_dm.permissions import Denied
from ai_dm.private import private_reply

BUTTONS = {
    "publish": "Publish release",
    "activate": "Activate and retain pins",
    "rollback": "Roll back and retain pins",
}


def accepts(text):
    return bool(text and text.split()[:2] in ([key, "synthetic"] for key in (*BUTTONS, "releases", "retention")))


def _sections(numbers):
    return ",".join(map(str, numbers)) or "none"


def _current(campaign):
    manifest = campaign.settings.manifest
    text = f"Private · {campaign.scope.campaign_id} · {campaign.rules.edition} · revision {campaign.revision}"
    if manifest == "empty":
        return text + "\nCurrent · empty"
    return text + "\nCurrent · " + "\n".join(f"`{b.version}` exclude {_sections(b.exclude)}" for b in manifest.books)


def _status(status: Status | Protection):
    if isinstance(status, Protection):
        return (
            f"Protected release `{status.version}` · {'enabled' if status.active else 'inactive'}\n"
            f"Manifest references {status.manifests} · gear instances {status.instances} · "
            f"automation checkpoints {status.history}\n"
            "Retain versions, instances, history, source, index and review. No deletion or automatic migration."
        )
    lines = [_current(status.campaign), "Recent publications · version and original job"]
    lines.extend(f"`{p.version}` · `{p.approval.job_id}`" for p in status.recent)
    lines.append("Recent switches · revision and resulting manifest")
    lines.extend(f"{c.campaign_revision} · {c.operation} · `{c.release_id}`" for c in status.changes)
    lines.extend([
        "Use `publish synthetic JOB PROFILES` after approval.",
        "Replace the whole selection with `activate synthetic VERSION=none` or use =1,2 to exclude sections.",
        "Use `rollback synthetic REV` (0 for initial empty) or `retention synthetic VERSION`.",
    ])
    return "\n".join(lines)


def _preview(review: Review):
    plan, req = review.plan, review.request
    lines = [_current(plan.campaign)]
    if req.operation == "publish":
        (decision,) = plan.decisions
        lines.extend([
            f"Job `{decision.job_id}` revision {decision.revision}",
            f"Source SHA-256 `{decision.payload.proposal.job.sha256}`",
            f"Approved version `{decision.digest}`",
            "Already published." if plan.unchanged else "Publish this immutable selection. No activation.",
        ])
    else:
        operation = "Replace whole manifest" if req.operation == "activate" else f"Restore revision {req.revision}"
        lines.append(f"{operation} · `{plan.projection.catalog.rules.release_id}`")
        if not plan.decisions:
            lines.append("Empty · disable all imports.")
    for decision in plan.decisions:
        proposal = decision.payload.proposal
        if plan.projection:
            book = next(b for b in plan.projection.manifest.books if b.version == decision.digest)
            lines.append(f"Version `{book.version}` · exclude {_sections(book.exclude)}")
            lines.append(f"Job `{decision.job_id}` · source `{book.source}`")
        lines.append(" ".join(f"#{c.section} {c.profile}" for c in proposal.choices))
    if plan.projection:
        lines.append(
            "Enabled spell and item citations become available privately to players. Visible outcomes go to the party. "
            "Checks stay host-only. Retain all sheet and gear versions. Mismatched pins block use or refresh. "
            "No grants, migration, refunds or history changes."
        )
        if plan.migration.incompatible_gear:
            lines.append("Existing gear would lose access to imported actions or recharge.")
        if plan.migration.incompatible_sheets:
            lines.append("Existing character pins would prevent refresh.")
        if plan.unchanged:
            lines.append("Already current.")
    if not plan.unchanged:
        lines.append("Confirm synthetic processing and sharing rights within two minutes or cancel.")
    return "\n".join(lines)


async def open_release(interaction, service, grant, number, instruction):
    releases = service.configuration.releases
    actor = grant.actor
    fields = instruction.split()
    options = {}
    if fields[0] in ("releases", "retention"):
        read = releases.status if fields[0] == "releases" else releases.protection
        status = await read(actor, grant, *fields[2:])
        message = _status(status)
        if status != await read(actor, grant, *fields[2:]):
            raise Denied()
    else:
        review = await releases.prepare(actor, grant, number, instruction)
        message = _preview(review)
        if not review.plan.unchanged:
            options["view"] = ReleaseView(service, review, label=BUTTONS[review.request.operation])
        await releases.verify_display(actor, grant, review)
    if (
        len(message.encode("utf-16-le")) > 4000
        or await service.dispatch(actor, "setup") != grant
        or not routed(interaction, actor, number)
    ):
        raise Denied()
    if await private_reply(interaction, message, **options) and options:
        releases.delivered(review)


class ReleaseView(ContentView):
    async def finish(self, actor, grant, number, review, confirm):
        releases = self.service.configuration.releases
        receipt = await releases.finish(actor, grant, number, review, confirm=confirm)
        self.stop()
        expected = replace(grant, revision=grant.revision + int(isinstance(receipt, Change)))
        if await self.service.dispatch(actor, "setup") != expected:
            raise Denied()
        if not receipt:
            return "Review cancelled."
        await releases.verify_receipt(actor, expected, receipt)
        if isinstance(receipt, Publication):
            return f"Published `{receipt.version}`. No activation."
        return f"Manifest saved at revision {receipt.campaign_revision} · `{receipt.release_id}`. History retained."
