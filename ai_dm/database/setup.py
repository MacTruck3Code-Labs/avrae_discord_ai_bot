"""Private configuration for reserved channels. Reviews never confer authority."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re
import time
from weakref import WeakValueDictionary

from ai_dm.database.adventures import AdventureService
from ai_dm.database.library import Library
from ai_dm.database.review import ContentService
from ai_dm.database.releases import ReleaseService
from ai_dm.database.models import CampaignState, Reservation, Rules, Settings
from ai_dm.database.schema import Conflict, content_fence, transaction
from ai_dm.database.store import Store, _campaign
from ai_dm.permissions import Actor, Denied, Grant, OperatorRole, authorize


@dataclass(frozen=True)
class Status:
    rules: Rules | None
    settings: Settings | None
    pending: bool

    @property
    def editable(self):
        # Existing provisioned encounters retain their own released rules, roster and timeout profile.
        return not self.pending and (self.rules is None or self.settings is not None)


@dataclass(frozen=True)
class Review:
    grant: Grant
    number: int
    before: Status
    rules: Rules
    settings: Settings
    deadline: float


def _number(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise Denied()


def proposal(role: OperatorRole, current: Status, fields: dict[str, str]) -> tuple[Rules, Settings]:
    if not current.editable or not isinstance(fields, dict):
        raise Denied()
    if any(type(value) is not str or len(value) > 260 for value in fields.values()):
        raise Denied()
    if role is OperatorRole.HOST:
        if set(fields) != {"edition", "party", "timeout", "manifest"}:
            raise Denied()
        edition = fields["edition"]
        if current.settings:
            if fields["manifest"] != current.settings.label or edition != current.rules.edition:
                raise Denied()
            rules, manifest = current.rules, current.settings.manifest
        else:
            if fields["manifest"] != "empty":
                raise Denied()
            rules, manifest = Rules(edition=edition, release_id=f"empty-{edition}-v1"), "empty"
        ids = [part.strip() for part in fields["party"].split(",")]
        if any(not re.fullmatch("[1-9][0-9]{0,18}", part) for part in ids):
            raise Denied()
        party = tuple(map(int, ids))
    elif role is OperatorRole.DELEGATED and current.settings and set(fields) == {"timeout"}:
        rules, party, manifest = current.rules, current.settings.party, current.settings.manifest
    else:
        raise Denied()
    timeout = fields["timeout"]
    if timeout != "pause" and not re.fullmatch("[1-9][0-9]{0,4}", timeout):
        raise Denied()
    settings = Settings(
        party=party, manifest=manifest, auto_decline_seconds=None if timeout == "pause" else int(timeout)
    )
    if settings == current.settings:
        raise Denied()
    return rules, settings


class SetupService:
    def __init__(self, store: Store):
        self.store = store
        self.db = store._db
        self.library = Library(self)
        self.content = ContentService(self.library)
        self.releases = ReleaseService(self.content)
        self.adventures = AdventureService(self.content)
        # Only live server-rendered reviews can be confirmed. Restart drops all outstanding controls.
        self._reviews = WeakValueDictionary()

    async def _authorize(self, actor: Actor, expected: Grant):
        if await authorize(self.store.authority, actor, "setup") != expected:
            raise Denied()

    async def _current(self, actor: Actor, grant: Grant, session):
        campaign = await _campaign(self.db, actor, session)
        if (
            campaign.scope.campaign_id != grant.campaign_id
            or campaign.revision != grant.revision
            or campaign.role(actor.user_id) != grant.operator_role
        ):
            raise Denied()
        if isinstance(campaign, Reservation):
            if grant.operator_role != OperatorRole.HOST:
                raise Denied()
            return campaign, Status(None, None, False)
        return campaign, Status(campaign.rules, campaign.settings, campaign.pending is not None)

    async def status(self, actor: Actor, expected: Grant) -> Status:
        await self._authorize(actor, expected)
        async with transaction(self.db) as session:
            _, current = await self._current(actor, expected, session)
        return current

    async def review(self, actor: Actor, expected: Grant, number: int, fields: dict[str, str]) -> Review:
        _number(number)
        current = await self.status(actor, expected)
        rules, settings = proposal(expected.operator_role, current, fields)
        if number in self._reviews:
            raise Denied()
        review = Review(expected, number, current, rules, settings, time.monotonic() + 120)
        self._reviews[number] = review
        return review

    async def finish(self, actor: Actor, expected: Grant, number: int, review: Review, *, confirm: bool) -> None:
        _number(number)
        await self._authorize(actor, expected)
        if (
            type(review) is not Review
            or review.grant != expected
            or number == review.number
            or type(confirm) is not bool
            or self._reviews.get(review.number) is not review
            or time.monotonic() >= review.deadline
        ):
            raise Denied()
        del self._reviews[review.number]
        if not confirm:
            return
        async with transaction(self.db) as session:
            campaign, current = await self._current(actor, expected, session)
            if current != review.before or not current.editable:
                raise Denied()
            scope = campaign.scope
            if await self.db.dm_character_state.find_one(
                {**scope.query(), "owner_id": {"$nin": list(review.settings.party)}}, {"_id": 1}, session=session
            ):
                raise Denied()
            if time.monotonic() >= review.deadline:
                raise Denied()
            revision = campaign.revision + 1
            if isinstance(campaign, Reservation):
                updated = CampaignState(
                    scope=scope,
                    operators=campaign.operators,
                    rules=review.rules,
                    revision=revision,
                    settings=review.settings,
                )
            else:
                updated = CampaignState.parse_obj(
                    {**campaign.dict(), "settings": review.settings, "revision": revision}
                )
            changed = await self.db.dm_campaigns.replace_one(
                {**scope.query(), "revision": campaign.revision, "pending": None}, updated.dict(), session=session
            )
            if changed.modified_count != 1:
                raise Conflict()
            await content_fence(self.db, scope, session)
            await self.db.dm_setup_audit.insert_one(
                {
                    "scope": scope.dict(),
                    "actor_id": actor.user_id,
                    "role": expected.operator_role.value,
                    "interactions": [review.number, number],
                    "committed_revision": revision,
                    "at": datetime.now(timezone.utc),
                    "rules": updated.rules.dict(),
                    "before": current.settings.dict() if current.settings else None,
                    "after": updated.settings.dict(),
                },
                session=session,
            )
