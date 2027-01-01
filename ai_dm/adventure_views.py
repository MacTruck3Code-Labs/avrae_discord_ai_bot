"""Private adventure controls. Only constrained IDs and validation findings, never body text or coordinates."""

from dataclasses import replace

from ai_dm.content_review import digest
from ai_dm.content_views import ContentView
from ai_dm.database.adventures import Approval, Change, Review
from ai_dm.map_delivery import routed
from ai_dm.permissions import Denied
from ai_dm.private import private_reply

PAGE_SIZE = 6
BUTTONS = {"review": "Approve template", "activate": "Activate template", "clear": "Clear selection"}
HELP = (
    "Attach synthetic adventure-v1 JSON with `stage EDITION adventure SOURCE_REF local-processing RIGHTS_REF`. "
    "Only upload content you may process locally and share with Discord. "
    "Use `review adventure JOB`, then `activate adventure VERSION CHAPTER ID,ID` or `clear adventure VERSION`. "
    "After all selected characters associate, use `/avrae-dm action:Begin the adventure` to start or resume."
)


def _start(start):
    if not start:
        return "none"
    return (
        f"`{start.version}`\nChapter `{start.chapter}` · entry `{start.location}` · "
        f"party {','.join(map(str, start.party))}"
    )


async def show(interaction, service, grant, number, *, control=None):
    adventures = service.configuration.adventures
    start = await adventures.status(grant.actor, grant)
    text = (
        f"Private adventures · campaign `{grant.campaign_id}` · revision {grant.revision}\n"
        f"Active · {_start(start)}\n{HELP}"
    )
    if (
        await service.dispatch(grant.actor, "setup") != grant
        or await adventures.status(grant.actor, grant) != start
        or not routed(interaction, grant.actor, number)
    ):
        raise Denied()
    if control:
        view, key = control
        view.check(interaction, number, key)
        view.stop()
    await private_reply(interaction, text)


def render(review: Review) -> str:
    plan, request = review.plan, review.request
    campaign = plan.campaign
    lines = [
        f"Private · `{campaign.scope.campaign_id}` · {campaign.rules.edition} · revision {campaign.revision}",
        f"Keep book manifest `{campaign.rules.release_id}` and all sheet and gear pins.",
    ]
    if request.operation == "review":
        report, data = plan.report, plan.template
        graph, job = data.graph, data.job
        lines.extend([
            f"adventure-v1 · job `{data.job_id}` · {job.origin} · owner only · local-processing",
            f"Source `{job.declaration.source_ref}` · {job.size} bytes · SHA-256 `{job.sha256}`",
            f"Template version `{digest(data)}`",
            "Chapters · " + ", ".join(c.id for c in graph.chapters),
            f"{len(graph.locations)} locations · {len(graph.encounters)} encounters · {len(graph.checks)} checks · "
            f"{len(graph.secrets)} secrets · {len(graph.rewards)} rewards",
        ])
        entries = report.problems or report.links
        offset = (request.page - 1) * PAGE_SIZE
        end = offset + PAGE_SIZE
        pages = (len(entries) + PAGE_SIZE - 1) // PAGE_SIZE
        if offset >= len(entries):
            raise Denied()
        lines.append(f"Dependencies · page {request.page}/{pages} · `review adventure JOB page N`")
        lines.extend(entries[offset:end])
        if report.problems:
            lines.append(f"Blocked · {len(entries)} problems. Correct the original and stage a new job.")
        elif plan.approval:
            lines.append("Approved. Check the current selection with `show adventures`.")
        else:
            lines.append(
                f"Validated {len(entries)} local references and all grids. Compare every page and original. "
                "Confirm synthetic rights and approve on page 1. No activation."
            )
    else:
        lines.extend([f"Current · {_start(campaign.adventure)}", f"Proposed · {_start(plan.selection)}"])
        if plan.selection:
            lines.append(f"Approved job `{plan.template.job_id}` · party order assigns the first spawn cells.")
        lines.append("Selection preserves saved progress. Use the same start to resume. No grants or reset.")
        if not plan.actionable(request):
            lines.append("Already current.")
    if plan.actionable(request):
        lines.append("Confirm within two minutes or cancel.")
    text = "\n".join(lines)
    if len(text.encode("utf-16-le")) > 4000:
        raise Denied()
    return text


async def open_adventure(interaction, service, grant, number, instruction):
    adventures = service.configuration.adventures
    review = await adventures.prepare(grant.actor, grant, number, instruction)
    message = render(review)
    options = {}
    if review.plan.actionable(review.request):
        options["view"] = AdventureView(service, review, label=BUTTONS[review.request.operation])
    await adventures.verify_display(grant.actor, grant, review)
    if await service.dispatch(grant.actor, "setup") != grant or not routed(interaction, grant.actor, number):
        raise Denied()
    if await private_reply(interaction, message, **options) and options:
        adventures.delivered(review)


class AdventureView(ContentView):
    async def finish(self, actor, grant, number, review, confirm):
        adventures = self.service.configuration.adventures
        receipt = await adventures.finish(actor, grant, number, review, confirm=confirm)
        self.stop()
        expected = replace(grant, revision=grant.revision + int(isinstance(receipt, Change)))
        if await self.service.dispatch(actor, "setup") != expected:
            raise Denied()
        if not receipt:
            return "Review cancelled."
        await adventures.verify_receipt(actor, expected, receipt)
        if isinstance(receipt, Approval):
            return (
                f"Approved template `{receipt.version}`. No activation. Use `activate adventure VERSION CHAPTER ID,ID`."
            )
        return f"Selection saved at revision {expected.revision} · {_start(receipt.after)}"
