"""Private setup transport. No provider, public sends or gameplay dispatch."""

import time
from dataclasses import replace

import disnake

from ai_dm import adventure_views, content_views, release_views, source_upload
from ai_dm.database.setup import Review, Status
from ai_dm.map_delivery import routed
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole
from ai_dm.private import DENIAL, defer_component, private_reply


TOPICS = ("Library", "Adventures", "Items", "Spells", "Creatures", "Rules", "Import status", "Backup", "Recovery")
UNAVAILABLE = "Unavailable here. No import, approval, activation, adventure start, backup or recovery was performed."
INVALID = (
    "Check your settings and make a change. Use 2014 or 2024, 1–12 distinct numeric member IDs, "
    "pause or 1–86400 seconds, and empty. Existing edition and manifest are pinned."
)


def _settings(rules, settings):
    policy = f"auto-decline after {settings.auto_decline_seconds}s" if settings.auto_decline_seconds else "pause"
    return (
        f"Edition {rules.edition} • {settings.label} manifest (`{rules.release_id}`)\n"
        f"Party IDs {', '.join(map(str, settings.party))}\nReaction policy — {policy}"
    )


def _summary(status):
    if status.rules is None:
        return "Reserved channel. Create a campaign to choose rules and party."
    if status.settings:
        return _settings(status.rules, status.settings)
    return f"Edition {status.rules.edition} • `{status.rules.release_id}` • Provisioned externally, read-only here."


def _header(grant):
    return f"**Campaign `{grant.campaign_id}`** • {grant.operator_role.value} • revision {grant.revision}"


def _status(grant, status):
    if isinstance(status, str):
        return status
    text = _header(grant) + "\n" + _summary(status)
    if status.pending:
        text += "\nA decision is pending. Setup changes are locked."
    elif status.editable:
        text += "\n" + (
            "Delegates can change only the timeout."
            if grant.operator_role is OperatorRole.DELEGATED
            else "Start empty. Use `releases synthetic` to manage published content. Party membership grants no access."
        )
    return text


def _route(interaction, grant, number, deadline, custom_id):
    if (
        not routed(interaction, grant.actor, number)
        or time.monotonic() >= deadline
        or interaction.data.custom_id != custom_id
    ):
        raise Denied()


async def _verify_display(interaction, service, grant, number, prepared):
    # Render first, then repeat the scoped read. A matching revision alone cannot validate a roster or timeout.
    if service.configuration is not None:
        if (
            not isinstance(prepared, Status)
            or await service.dispatch(grant.actor, "setup") != grant
            or await service.configuration.status(grant.actor, grant) != prepared
        ):
            raise Denied()
    elif not isinstance(prepared, str):
        raise Denied()
    if not routed(interaction, grant.actor, number):
        raise Denied()


def _menu(service, grant, status, instruction, attachment):
    if isinstance(status, str) and (instruction is not None or attachment is not None):
        return status, {}
    if attachment is not None:
        return "Attachments are unsupported. No file was read or imported.", {}
    phrase = (instruction or "").strip().casefold().removesuffix(".")
    if phrase in ("show campaign", "show campaign status", "check setup status"):
        return _status(grant, status), {}
    for topic in TOPICS:
        if phrase in (topic.lower(), f"show {topic.lower()}"):
            return f"{topic} — {UNAVAILABLE}", {}
    if phrase not in ("", "create campaign", "create a campaign", "configure campaign", "change timeout"):
        return "Unsupported instruction. Open /avrae-setup without options.", {}
    return _status(grant, status), {"view": SetupView(service, grant, status)}


def _library_enabled(grant, status):
    return isinstance(status, Status) and status.settings is not None and grant.operator_role is OperatorRole.HOST


async def _library_reply(interaction, service, grant, number, status, *, staged=None, control=None):
    library = service.configuration.library
    rows = await library.recent(grant)
    message = "Private library • up to eight recent staged jobs. Nothing activated."
    if staged:
        message = f"Staged job `{staged}`. Nothing activated."
    else:
        for job, kind, size in rows:
            message += f"\n`{job}` • {kind} • {size} bytes"
        message += (
            "\nOnly upload material you may process locally and share with Discord. "
            "Attach a file with instruction `stage EDITION FORMAT SOURCE_REF local-processing RIGHTS_REF`. "
            "Use pdf, txt, md, json, pack or adventure (synthetic JSON). "
            "Use the private host CLI for manual entries or large files."
        )
        message += "\n" + content_views.HELP
    if await library.recent(grant) != rows:
        raise Denied()
    await _verify_display(interaction, service, grant, number, status)
    if control:
        view, key = control
        view.check(interaction, number, key)
        view.stop()
    await private_reply(interaction, message)


async def open_setup(interaction, service, grant, number, instruction, attachment):
    status = await service.setup(grant.actor, grant)
    if _library_enabled(grant, status):
        if attachment is not None:
            if not status.editable:
                raise Denied()
            declaration = source_upload.declaration(instruction or "")

            async def read(limit):
                if not routed(interaction, grant.actor, number):
                    raise Denied()
                data = await source_upload.read_attachment(
                    attachment, grant.actor.channel_id, declaration.format, limit
                )
                if not routed(interaction, grant.actor, number):
                    raise Denied()
                return data

            job = await service.configuration.library.stage(grant, declaration, read, interaction_id=number)
            return await _library_reply(interaction, service, grant, number, status, staged=job)
        if (instruction or "").strip().casefold().removesuffix(".") in ("adventures", "show adventures"):
            return await adventure_views.show(interaction, service, grant, number)
        if (instruction or "").startswith(("review adventure ", "activate adventure ", "clear adventure ")):
            return await adventure_views.open_adventure(interaction, service, grant, number, instruction)
        if release_views.accepts(instruction):
            return await release_views.open_release(interaction, service, grant, number, instruction)
        if (instruction or "").strip().startswith(("review synthetic ", "correct synthetic ")):
            return await content_views.open_review(
                interaction, service, grant, number, instruction, status.settings.manifest
            )
        if (instruction or "").strip().casefold().removesuffix(".") in (
            "library",
            "show library",
            "import status",
            "show import status",
        ):
            return await _library_reply(interaction, service, grant, number, status)
    message, options = _menu(service, grant, status, instruction, attachment)
    await _verify_display(interaction, service, grant, number, status)
    await private_reply(interaction, message, **options)


class SetupView(disnake.ui.View):
    """Single-use controls. Opening a modal must be the first acknowledgement."""

    def __init__(self, service, grant: Grant, status=None, *, review: Review | None = None):
        super().__init__(timeout=120)
        self.service = service
        self.grant = grant
        self.review = review
        self.deadline = review.deadline if review else time.monotonic() + 120
        self.used = False
        self.edit_id = None
        if review:
            self.add_control("Confirm changes", "confirm", primary=True)
            self.add_control("Cancel", "cancel")
        else:
            self.add_control("Check setup status", "status")
            if isinstance(status, Status):
                if status.editable:
                    label = "Create campaign" if not status.rules else "Configure campaign"
                    if grant.operator_role is OperatorRole.DELEGATED:
                        label = "Change timeout"
                    self.edit_id = self.add_control(label, "edit", primary=True)
                for topic in TOPICS:
                    self.add_control(topic, topic)

    def add_control(self, label, operation, *, primary=False):
        button = disnake.ui.Button(
            label=label, style=disnake.ButtonStyle.primary if primary else disnake.ButtonStyle.secondary
        )

        async def clicked(interaction):
            try:
                await self.handle(interaction, button.custom_id, operation)
            except Exception:
                await private_reply(interaction, DENIAL)

        button.callback = clicked
        self.add_item(button)
        return button.custom_id

    def check(self, interaction, number, custom_id):
        if self.is_finished() or custom_id not in {item.custom_id for item in self.children}:
            raise Denied()
        _route(interaction, self.grant, number, self.deadline, custom_id)

    async def interaction_check(self, interaction):
        try:
            number, key = interaction.id, interaction.data.custom_id
            self.check(interaction, number, key)
            if self.used:
                raise Denied()
            if key != self.edit_id:
                await defer_component(interaction)
            if await self.service.dispatch(self.grant.actor, "setup") != self.grant or self.used:
                raise Denied()
            self.check(interaction, number, key)
            return True
        except Exception:
            await private_reply(interaction, DENIAL)
            return False

    async def handle(self, interaction, key, operation):
        number = interaction.id
        self.check(interaction, number, key)
        if self.used:
            raise Denied()
        self.used = True
        if operation != "edit":
            await defer_component(interaction)
        actor = Actor.from_interaction(interaction)
        status = await self.service.setup(actor, self.grant)
        self.check(interaction, number, key)
        if self.review:
            self.stop()
            confirm = operation == "confirm"
            await self.service.configuration.finish(actor, self.grant, number, self.review, confirm=confirm)
            updated = replace(self.grant, revision=self.grant.revision + int(confirm))
            if await self.service.dispatch(actor, "setup") != updated or not routed(interaction, actor, number):
                raise Denied()
            message = f"Campaign settings saved at revision {updated.revision}." if confirm else "Review cancelled."
            return await private_reply(interaction, message)

        if operation == "Adventures" and _library_enabled(self.grant, status):
            return await adventure_views.show(interaction, self.service, self.grant, number, control=(self, key))
        if operation in ("Library", "Import status") and _library_enabled(self.grant, status):
            return await _library_reply(interaction, self.service, self.grant, number, status, control=(self, key))
        if operation == "edit":
            if not status.editable:
                raise Denied()
            modal = CampaignForm(self.service, self.grant, status)
        else:
            message = _status(self.grant, status) if operation == "status" else f"{operation} — {UNAVAILABLE}"
        await _verify_display(interaction, self.service, self.grant, number, status)
        self.check(interaction, number, key)
        self.stop()
        if operation == "edit":
            return await interaction.response.send_modal(modal=modal)
        await private_reply(interaction, message)

    async def on_error(self, error, item, interaction):
        await private_reply(interaction, DENIAL)


class CampaignForm(disnake.ui.Modal):
    def __init__(self, service, grant: Grant, status: Status):
        self.service = service
        self.grant = grant
        self.deadline = time.monotonic() + 120
        self.used = False
        settings = status.settings
        fields = []
        if grant.operator_role is OperatorRole.HOST:
            fields.extend([
                disnake.ui.TextInput(
                    label="Edition (2014 or 2024)",
                    custom_id="edition",
                    max_length=4,
                    value=status.rules.edition if status.rules else None,
                ),
                disnake.ui.TextInput(
                    label="Party (1–12 comma-separated Discord IDs)",
                    custom_id="party",
                    max_length=260,
                    value=", ".join(map(str, settings.party)) if settings else None,
                ),
                disnake.ui.TextInput(
                    label="Manifest (empty at creation, then keep)",
                    custom_id="manifest",
                    max_length=9,
                    value=settings.label if settings else None,
                ),
            ])
        fields.append(
            disnake.ui.TextInput(
                label="Timeout (pause or 1–86400 seconds)",
                custom_id="timeout",
                max_length=5,
                value=str(settings.auto_decline_seconds or "pause") if settings else None,
            )
        )
        super().__init__(title="Campaign settings", components=fields, timeout=120)

    async def callback(self, interaction):
        try:
            number = interaction.id
            _route(interaction, self.grant, number, self.deadline, self.custom_id)
            if self.used:
                raise Denied()
            self.used = True
            await defer_component(interaction)
            actor = Actor.from_interaction(interaction)
            if await self.service.dispatch(actor, "setup") != self.grant:
                raise Denied()
            _route(interaction, self.grant, number, self.deadline, self.custom_id)
            try:
                review = await self.service.configuration.review(actor, self.grant, number, interaction.text_values)
            except ValueError:
                return await private_reply(interaction, INVALID)
            message = (
                f"{_header(self.grant)}\n**Current**\n{_summary(review.before)}\n"
                f"**Proposed**\n{_settings(review.rules, review.settings)}\n"
                "No permissions or content will be granted. Confirm within two minutes."
            )
            view = SetupView(self.service, self.grant, review=review)
            await _verify_display(interaction, self.service, self.grant, number, review.before)
            _route(interaction, self.grant, number, self.deadline, self.custom_id)
            await private_reply(interaction, message, view=view)
        except Exception:
            await private_reply(interaction, DENIAL)
