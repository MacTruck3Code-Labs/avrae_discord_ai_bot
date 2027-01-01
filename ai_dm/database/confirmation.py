"""One-use confirmations shared by book releases and adventure templates. No durable authority here."""

from abc import ABC, abstractmethod
import time
from typing import Callable, Generic, TypeVar
from weakref import WeakValueDictionary

from ai_dm.database.review import ContentService, _number
from ai_dm.permissions import Actor, Denied, Grant

ReviewType = TypeVar("ReviewType")


class ConfirmationService(Generic[ReviewType], ABC):
    def __init__(self, content: ContentService, parse: Callable, review_type: type[ReviewType]):
        self.content = content
        self.db = content.db
        self._parse = parse
        self._review_type = review_type
        self._prepared = WeakValueDictionary()
        self._live = WeakValueDictionary()

    @abstractmethod
    async def _read(self, actor, grant, req, *, review=None, number=None):
        """Revalidate the plan. On confirmation recheck the live control inside the transaction."""

    async def prepare(self, actor: Actor, grant: Grant, interaction: int, instruction: str) -> ReviewType:
        _number(interaction)
        req = self._parse(instruction)
        plan = await self._read(actor, grant, req)
        if interaction in self._prepared or interaction in self._live:
            raise Denied()
        review = self._review_type(grant, interaction, time.monotonic() + 120, req, plan)
        self._prepared[interaction] = review
        return review

    async def verify_display(self, actor, grant, review):
        if (
            review.grant != grant
            or self._prepared.get(review.interaction) is not review
            or review.plan != await self._read(actor, grant, review.request)
            or time.monotonic() >= review.deadline
        ):
            raise Denied()

    def delivered(self, review):
        if (
            self._prepared.get(review.interaction) is not review
            or not review.actionable
            or time.monotonic() >= review.deadline
        ):
            raise Denied()
        del self._prepared[review.interaction]
        self._live[review.interaction] = review

    def _check(self, grant, number, review):
        _number(number)
        if (
            type(review) is not self._review_type
            or self._live.get(review.interaction) is not review
            or review.grant != grant
            or number == review.interaction
            or time.monotonic() >= review.deadline
        ):
            raise Denied()

    async def finish(self, actor: Actor, grant: Grant, number: int, review: ReviewType, *, confirm: bool):
        await self.content._authorize(actor, grant)
        self._check(grant, number, review)
        if type(confirm) is not bool:
            raise Denied()
        if not confirm:
            del self._live[review.interaction]
            return None
        result = await self._read(actor, grant, review.request, review=review, number=number)
        self._live.pop(review.interaction, None)
        return result
