"""T03/T23 local setup policy. Registered end-to-end callbacks also run in the self-host probe."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from ai_dm.database.models import Rules, Settings
from ai_dm.database.setup import Status, proposal
from ai_dm.permissions import Denied, OperatorRole
from ai_dm.private import DENIAL
from tests.selfhost.persistence import A, reaction_scene
from tests.unit.managed_commands_test import OPERATOR, fresh_component, interaction, invoke, registered_cog
from tests.unit.managed_reactions_test import create


HOST = OperatorRole.HOST
DELEGATE = OperatorRole.DELEGATED
FRESH = Status(None, None, False)
FIELDS = dict(edition="2014", party="11, 22", timeout="pause", manifest="empty")


class SetupPolicy(unittest.TestCase):
    def test_explicit_edition_roster_and_empty_manifest_only(self):
        for edition in ("2014", "2024"):
            rules, settings = proposal(HOST, FRESH, {**FIELDS, "edition": edition})
            self.assertEqual(rules, Rules(edition=edition, release_id=f"empty-{edition}-v1"))
            self.assertEqual(settings, Settings(party=(11, 22), auto_decline_seconds=None, manifest="empty"))
        for name in FIELDS:
            with self.assertRaises(Denied):
                proposal(HOST, FRESH, {k: v for k, v in FIELDS.items() if k != name})
        for key, bad in {
            "edition": ["2015", 2014, "2014/2024"],
            "party": ["", "1,1", "1,01", "0", "1,", "1.0", "３", str(2**63), ",".join(map(str, range(1, 14)))],
            "timeout": ["", "0", "-1", "86401", "skip", True],
            "manifest": ["latest", "approved", {"$ne": None}, "empty\n", "empty + imported"],
            "role": ["host"],
            "campaign_id": ["other"],
        }.items():
            for value in bad:
                with self.subTest(key=key, value=value), self.assertRaises((Denied, ValueError)):
                    proposal(HOST, FRESH, {**FIELDS, key: value})

    def test_scope_and_immutable_pins(self):
        rules, settings = proposal(HOST, FRESH, FIELDS)
        live = Status(rules, settings, False)
        for role, status, fields in (
            (DELEGATE, FRESH, FIELDS),
            (DELEGATE, live, {**FIELDS, "timeout": "1"}),
            (DELEGATE, live, {"party": "33", "timeout": "1"}),
            (HOST, live, FIELDS),
            (HOST, live, {**FIELDS, "edition": "2024"}),
            (HOST, Status(rules, None, False), FIELDS),
            (HOST, Status(rules, settings, True), {**FIELDS, "party": "33"}),
            (None, live, {"timeout": "1"}),
        ):
            with self.assertRaises(Denied):
                proposal(role, status, fields)
        same, updated = proposal(DELEGATE, live, {"timeout": "86400"})
        self.assertEqual((same, updated.party, updated.auto_decline_seconds), (rules, settings.party, 86400))

    def test_only_configured_timeout_sets_new_deadline(self):
        engine = create(reaction_scene(A, "2014"))
        for value, deadline in (("pause", None), ("60", 60010)):
            _, settings = proposal(HOST, FRESH, {**FIELDS, "timeout": value})
            entry = engine.checkpoint(1, 500, None, None, 10, settings=settings)
            self.assertTrue(entry.waiting)
            self.assertEqual(entry.deadline, deadline)


class SetupDelivery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.authority = SimpleNamespace(resolve=AsyncMock())
        self.cog = registered_cog(self, self.authority)
        self.status = Status(*proposal(HOST, FRESH, {**FIELDS, "timeout": "37"}), False)
        self.configuration = SimpleNamespace(status=AsyncMock(), finish=AsyncMock())
        self.cog.service.configuration = self.configuration

    async def display(self, screen, role, change=None):
        self.authority.resolve.return_value = replace(OPERATOR, operator_role=role)
        self.configuration.status.side_effect = None
        self.configuration.status.return_value = self.status
        inter = interaction()
        if screen in ("button", "form"):
            await invoke(self.cog, "avrae-setup", inter)
            view = inter.followup.send.await_args.kwargs["view"]
            button = view.children[1 if screen == "form" else 0]
            inter = fresh_component(view)
            inter.data.custom_id = button.custom_id
        inter.response.send_modal = AsyncMock()

        async def prepare(actor, grant):
            # Change the live state after the scoped read, before its result reaches the transport.
            self.configuration.status.side_effect = None
            if change == "revoke":
                self.authority.resolve.return_value = None
            elif change == "new revision":
                self.authority.resolve.return_value = replace(grant, revision=grant.revision + 1)
            elif change == "same revision":
                settings = self.status.settings.copy(update={"auto_decline_seconds": 90})
                self.configuration.status.return_value = replace(self.status, settings=settings)
            elif change == "pending":
                self.configuration.status.return_value = replace(self.status, pending=True)
            elif change == "read failed":
                self.configuration.status.side_effect = TimeoutError("private diagnostic")
            elif change == "route":

                async def drift(*args):
                    inter.channel_id += 1
                    return self.status

                self.configuration.status.side_effect = drift
            return self.status

        self.configuration.status.side_effect = prepare
        if screen in ("button", "form"):
            await view._scheduled_task(button, inter)
        else:
            options = {"instruction": "show campaign status"} if screen == "instruction" else {}
            await invoke(self.cog, "avrae-setup", inter, **options)
        inter.channel.send.assert_not_awaited()
        self.configuration.finish.assert_not_awaited()
        return inter

    async def test_withhold_details_when_access_or_snapshot_changes_after_read(self):
        for screen in ("menu", "instruction", "button", "form"):
            for change in ("revoke", "new revision", "same revision", "pending", "read failed", "route"):
                with self.subTest(screen=screen, change=change):
                    inter = await self.display(screen, DELEGATE, change)
                    inter.response.send_modal.assert_not_awaited()
                    if screen == "form":
                        inter.response.send_message.assert_awaited_once_with(DENIAL, ephemeral=True)
                        inter.followup.send.assert_not_awaited()
                    else:
                        inter.followup.send.assert_awaited_once_with(DENIAL, ephemeral=True)
                        inter.response.send_message.assert_not_awaited()

    async def test_current_scope_can_receive_status_and_role_specific_form(self):
        for role in (HOST, DELEGATE):
            for screen in ("menu", "instruction", "button", "form"):
                with self.subTest(screen=screen, role=role):
                    inter = await self.display(screen, role)
                    if screen == "form":
                        inter.response.send_modal.assert_awaited_once()
                        form = inter.response.send_modal.await_args.kwargs["modal"]
                        fields = {field.custom_id: field.value for row in form.components for field in row.children}
                        self.assertEqual(fields["timeout"], "37")
                        self.assertEqual(set(fields), set(FIELDS) if role == HOST else {"timeout"})
                        inter.followup.send.assert_not_awaited()
                    else:
                        call = inter.followup.send.await_args
                        self.assertTrue(call.kwargs["ephemeral"])
                        self.assertIn("Party IDs 11, 22", call.args[0])
                        self.assertIn("37s", call.args[0])
                        self.assertEqual("view" in call.kwargs, screen == "menu")
