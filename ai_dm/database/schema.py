"""Additive v1 initialization. Index conflicts, duplicate data and future versions fail startup."""

from contextlib import asynccontextmanager

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import IndexModel
from pymongo.errors import DuplicateKeyError, OperationFailure
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


class Conflict(Exception):
    """Duplicate key or conflicting write. Re-read the scoped record before deciding what to do."""


class WriteConflict(Conflict):
    """A known-aborted snapshot, distinct from a duplicate key or uncertain commit."""


async def content_fence(db, scope, session):
    """Serialize setup changes, extraction inserts and decisions without modifying gameplay or original records."""
    await db.dm_content_epochs.update_one(
        {"_id": scope.dict()}, {"$inc": {"sequence": 1}}, upsert=True, session=session
    )


@asynccontextmanager
async def transaction(db: AsyncIOMotorDatabase):
    # Single attempt. Never re-execute application code on an ambiguous commit.
    try:
        async with await db.client.start_session() as session:
            async with session.start_transaction(
                read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"), max_commit_time_ms=5000
            ):
                yield session
    except DuplicateKeyError:
        raise Conflict() from None
    except OperationFailure as exc:
        if exc.code == 112 and not exc.has_error_label("UnknownTransactionCommitResult"):
            raise WriteConflict() from None
        raise


SCOPE = ("scope.guild_id", "scope.channel_id", "scope.campaign_id")
ACTION = (*SCOPE, "phase.action_id")
PHASE = (*ACTION, "phase.phase_id")


def unique(*fields, **options):
    return IndexModel([(field, 1) for field in fields], unique=True, **options)


SOURCE = (*SCOPE, "owner_id", "visibility", "edition", "version")
INDEXES = {
    "dm_worlds": [unique(*(f"start.{key}" for key in SCOPE), "start.version")],
    "dm_adventure_templates": [
        unique(*SCOPE, "version"),
        unique(*SCOPE, "owner_id", "template.job_id"),
        unique(*SCOPE, "interactions"),
    ],
    "dm_adventure_changes": [unique(*SCOPE, "campaign_revision"), unique(*SCOPE, "interactions")],
    "dm_content_releases": [unique(*SCOPE, "version"), unique(*SCOPE, "interactions")],
    "dm_content_changes": [
        unique(*SCOPE, "campaign_revision"),
        unique(*SCOPE, "interactions"),
        IndexModel([(key, 1) for key in (*SCOPE, "release_id")]),
    ],
    "dm_content_decisions": [
        unique(*SCOPE, "owner_id", "job_id", "digest"),
        unique(*SCOPE, "owner_id", "job_id", "revision", partialFilterExpression={"operation": "corrected"}),
        unique(*SCOPE, "interactions"),
    ],
    "dm_extractions": [
        unique(*SOURCE, "job_id"),
        IndexModel([(key, 1) for key in (*SOURCE, "names")]),
    ],
    "dm_source_index": [
        unique(*SOURCE, "job_id", "candidate_id"),
        IndexModel([(key, 1) for key in (*SOURCE, "job_id", "terms")]),
    ],
    "dm_sourcebooks": [
        unique(*SCOPE, "owner_id", "sha256"),
        unique("interaction_id", partialFilterExpression={"interaction_id": {"$type": "number"}}),
        IndexModel([(key, 1) for key in (*SCOPE, "owner_id")] + [("created", -1), ("_id", -1)]),
    ],
    "dm_campaigns": [unique("scope.guild_id", "scope.channel_id"), unique("scope.guild_id", "scope.campaign_id")],
    "dm_setup_audit": [
        unique(*SCOPE, "committed_revision"),
        unique("interactions"),
    ],
    "dm_character_state": [unique(*SCOPE, "character_id"), unique(*SCOPE, "owner_id")],
    "dm_combat_state": [unique(*(f"facts.manifest.{key}" for key in SCOPE))],
    "dm_scenes": [unique(*(f"facts.manifest.{key}" for key in SCOPE), "facts.owner_id", "facts.character_id")],
    "dm_inventory": [
        unique(*SCOPE, "instance_id"),
        IndexModel([(key, 1) for key in (*SCOPE, "owner_id", "character_id", "offered")]),
    ],
    "dm_action_journal": [
        unique(*ACTION, partialFilterExpression={"previous_phase_id": None}),
        unique(*PHASE),
        unique(*SCOPE, "interaction_id"),
        unique(*SCOPE, "committed_revision"),
        IndexModel(
            [(key, 1) for key in (*SCOPE, "start.version", "committed_revision")],
            partialFilterExpression={"start.version": {"$exists": True}},
        ),
    ],
    "dm_refresh": [unique(*(f"approval.{key}" for key in (*SCOPE, "owner_id", "character_id")))],
    "dm_outbox": [
        unique(*PHASE),
        IndexModel([(key, 1) for key in (*SCOPE, "actor_id", "status")]),
    ],
}


async def migrate(db: AsyncIOMotorDatabase) -> None:
    hello = await db.client.admin.command("hello")
    if hello.get("setName") != "avrae-rs" or not hello.get("isWritablePrimary"):
        raise RuntimeError("Managed persistence requires the writable avrae-rs primary")
    key = {"_id": "managed"}
    schema = await db.dm_schema.find_one(key)
    if schema is not None and (type(schema.get("version")) is not int or schema["version"] != 1):
        raise RuntimeError("Unsupported managed schema")
    for name, indexes in INDEXES.items():
        await db[name].create_indexes(indexes)
    # Record completion only after all indexes exist. Verify a real transaction even on restart.
    async with transaction(db) as session:
        await db.dm_schema.update_one(
            {**key, "version": 1}, {"$setOnInsert": {"version": 1}}, upsert=True, session=session
        )
        await db.selfhost_health.update_one(
            {"_id": "managed"}, {"$set": {"transactions": True}}, upsert=True, session=session
        )
