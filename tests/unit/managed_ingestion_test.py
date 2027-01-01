"""T20/T22. Only original synthetic prose and metadata, no network."""

import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId

from ai_dm.database.models import Scope
from ai_dm.ingestion import inspect_source, MIB
from ai_dm.permissions import Denied
from ai_dm.source_upload import declaration, read_attachment
from ai_dm.source_volume import object_key, publish

PACK = b'{"name":"Frostwork","items":[{"name":"Glass Finch","desc":"A tiny ice bird."}]}'
RAW = b"On the tide flats.\r\n\fThe sun sets."
SCOPE = Scope(guild_id=1, channel_id=2, campaign_id="north")


class Formats(unittest.TestCase):
    def test_pages_and_homebrew_compatibility(self):
        from cogs5e.models.homebrew import Pack

        for kind in ("txt", "md"):
            source = inspect_source(RAW, kind)
            self.assertEqual(source.pages, (1, 2))
            self.assertEqual(source.sha256, hashlib.sha256(RAW).hexdigest())
        self.assertEqual(inspect_source(b"An entry", "manual").pages, (1,))
        pages = b'{"pages":[{"page":7,"text":"Icy"},{"page":12,"text":"Sunlit"}]}'
        self.assertEqual(inspect_source(pages, "json").pages, (7, 12))
        self.assertEqual(inspect_source(PACK, "pack").pages, ())
        # Supply server-only container metadata separately, never trust it from an upload.
        pack = Pack.from_dict(dict(json.loads(PACK), _id=ObjectId(), owner=3, public=False, image="", desc=""))
        self.assertEqual((pack.items[0].name, pack.items[0].description), ("Glass Finch", "A tiny ice bird."))

    def test_reject_bad_formats_before_staging(self):
        for raw in (
            b"",
            b" \t",
            b"PK\x03\x04",
            b"\x1f\x8b",
            b"%PDF-1.4",
            b"%PDF-1.7 image-only",
            b"#!/bin/sh\necho hello",
            b"import os",
            b"Hello\n!alias test",
            b"<script>hi()",
            b"{{code}}",
            b"\xff",
            b"\x00",
            b"x\f" * 2049,
            b'{"script":"x"}',
        ):
            with self.subTest(raw=raw[:10]), self.assertRaises(ValueError):
                inspect_source(raw, "md")
        for raw in (
            b'{"pages":[]}',
            b'{"pages":[],"pages":[{"page":1,"text":"ok"}]}',
            b'{"pages":[{"page":true,"text":"abc"}]}',
            b'{"pages":[{"page":1,"text":"x","alias":"go"}]}',
            b'{"pages":[{"page":3,"text":"a"},{"page":3,"text":"b"}]}',
            b'{"pages":[{"page":1,"text":"\\u003cscript>"}]}',
            b"[" * 600,
            b"9" * 20000,
            b"x" * (MIB + 1),
        ):
            with self.assertRaises(ValueError):
                inspect_source(raw, "json")
        for raw in (PACK.replace(b'"desc"', b'"automation"'), PACK.replace(b'"items"', b'"public":true,"items"')):
            with self.assertRaises(ValueError):
                inspect_source(raw, "pack")
        with self.assertRaises(ValueError):
            inspect_source(RAW, "txt", "0" * 64)
        with self.assertRaises(ValueError):
            inspect_source(RAW, "manual")

    def test_private_volume_immutable_and_isolated(self):
        source = inspect_source(RAW, "txt")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = publish(root, SCOPE, 3, RAW, source)
            self.assertEqual(publish(root, SCOPE, 3, RAW, source), key)
            self.assertEqual((root / key).read_bytes(), RAW)
            self.assertEqual((root / key).stat().st_mode & 0o777, 0o600)
            self.assertNotEqual(object_key(SCOPE, 4, source.sha256), key)
            self.assertNotEqual(object_key(SCOPE.copy(update={"channel_id": 8}), 3, source.sha256), key)
            (root / key).write_bytes(b"Broken")
            with self.assertRaises(ValueError):
                publish(root, SCOPE, 3, RAW, source)
            self.assertEqual((root / key).read_bytes(), b"Broken")
            (root / object_key(SCOPE, 4, source.sha256)).symlink_to(root / key)
            with self.assertRaises(OSError):
                publish(root, SCOPE, 4, RAW, source)
            root.chmod(0o755)
            with self.assertRaises(PermissionError):
                publish(root, SCOPE, 3, RAW, source)


class Upload(unittest.IsolatedAsyncioTestCase):
    async def test_only_same_channel_declared_attachments(self):
        fields = dict(
            size=3,
            id=7,
            content_type="text/plain",
            filename="sun.txt",
            url="https://cdn.discordapp.com/attachments/2/7/sun.txt?ex=abcd",
        )
        for text in (
            "stage",
            "stage 2014 pdf sample local-processing fixture",
            "stage 2014 txt sample no fixture",
            "stage 2014 txt ../path local-processing x",
        ):
            with self.assertRaises((Denied, ValueError)):
                declaration(text)
        with patch("ai_dm.source_upload.aiohttp.ClientSession") as session:
            for change in (
                dict(size=MIB + 1),
                dict(size=True),
                dict(content_type="text/html"),
                dict(filename="test.py"),
                dict(id=8),
                dict(url="https://invalid.example"),
                dict(url=fields["url"].replace("/2/", "/3/")),
            ):
                with self.assertRaises(Denied):
                    await read_attachment(SimpleNamespace(**{**fields, **change}), 2, "txt", MIB)
            session.assert_not_called()
            client = session.return_value.__aenter__.return_value
            client.get = MagicMock()
            response = client.get.return_value.__aenter__.return_value
            response.status, response.content_length, response.headers = 200, 3, {}
            response.content = SimpleNamespace(
                readexactly=AsyncMock(return_value=b"sun"), read=AsyncMock(return_value=b"")
            )
            self.assertEqual(await read_attachment(SimpleNamespace(**fields), 2, "txt", MIB), b"sun")
            response.content.readexactly.assert_awaited_once_with(3)
            self.assertFalse(client.get.call_args.kwargs["allow_redirects"])
            for status, size, headers in (
                (302, 3, {}),
                (200, None, {}),
                (200, 4, {}),
                (200, 3, {"Content-Encoding": "gzip"}),
            ):
                response.status, response.content_length, response.headers = status, size, headers
                with self.assertRaises(Denied):
                    await read_attachment(SimpleNamespace(**fields), 2, "txt", MIB)
