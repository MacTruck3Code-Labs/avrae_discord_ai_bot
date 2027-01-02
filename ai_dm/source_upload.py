"""Read only a declared, same-channel Discord attachment. No arbitrary URL or redirect support."""

import re

import aiohttp

from ai_dm.ingestion import Declaration, MIB
from ai_dm.permissions import Denied

MIME = {
    "pdf": ("application/pdf",),
    "txt": ("text/plain",),
    "md": ("text/markdown", "text/plain"),
    "json": ("application/json",),
    "pack": ("application/json",),
    "adventure": ("application/json",),
}


def declaration(instruction: str) -> Declaration:
    verb, edition, kind, source, rights, evidence = instruction.split()
    if verb != "stage" or kind not in MIME:
        raise Denied()
    return Declaration(edition=edition, format=kind, source_ref=source, rights=rights, rights_ref=evidence)


async def read_attachment(attachment, channel_id: int, kind: str, limit: int) -> bytes:
    # disnake.Attachment.read() buffers an entire response without a byte cap.
    size, filename, url = attachment.size, attachment.filename, attachment.url
    suffix = "json" if kind in ("pack", "adventure") else kind
    if (
        type(size) is not int
        or not 0 < size <= min(limit, MIB)
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}\." + suffix, filename)
        or (attachment.content_type or "").split(";")[0].lower() not in MIME[kind]
        or type(attachment.id) is not int
        or attachment.id <= 0
        or not re.fullmatch(
            rf"https://cdn\.discordapp\.com/attachments/{channel_id}/{attachment.id}/{re.escape(filename)}"
            r"(?:\?[A-Za-z0-9_&=.-]{1,1024})?",
            url,
        )
    ):
        raise Denied()
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout, auto_decompress=False) as client:
        async with client.get(url, allow_redirects=False, headers={"Accept-Encoding": "identity"}) as response:
            if response.status != 200 or response.content_length != size or response.headers.get("Content-Encoding"):
                raise Denied()
            raw = await response.content.readexactly(size)
            if await response.content.read(1):
                raise Denied()
            return raw
