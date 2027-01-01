"""No parser imports in the bot. Bound the child independently of its own resource controls."""

from pathlib import Path
import subprocess
import sys
import tempfile


def pages(raw: bytes) -> tuple[int, ...]:
    worker = Path(__file__).with_name("pdf_worker.py")
    try:
        with tempfile.TemporaryFile() as result:
            process = subprocess.run(
                [sys.executable, "-I", "-B", str(worker)],
                cwd="/",
                env={},
                close_fds=True,
                input=raw,
                stdout=result,
                stderr=subprocess.DEVNULL,
                timeout=8,
            )
            result.seek(0)
            reply = result.read(3)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("PDF inspection unavailable") from None
    count = int.from_bytes(reply, "big")
    if process.returncode or len(reply) != 2 or not 1 <= count <= 256:
        raise ValueError("Unsupported PDF")
    return tuple(range(1, count + 1))


def _exchange(child, raw: bytes) -> bytes:
    """Bound both pipes even if the worker stalls, overproduces or fails before consuming stdin."""
    import os
    import selectors
    import time

    deadline = time.monotonic() + 8
    pending = memoryview(raw)
    output = bytearray()
    limit = 2 + 4 * 256 + 1024 * 1024
    with selectors.DefaultSelector() as poll:
        poll.register(child.stdin, selectors.EVENT_WRITE)
        poll.register(child.stdout, selectors.EVENT_READ)
        while poll.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            for key, event in poll.select(remaining):
                if event == selectors.EVENT_WRITE:
                    sent = os.write(key.fd, pending[:4096])
                    pending = pending[sent:]
                    if not pending:
                        poll.unregister(child.stdin)
                        child.stdin.close()
                else:
                    block = os.read(key.fd, min(65536, limit + 1 - len(output)))
                    if not block:
                        poll.unregister(child.stdout)
                    output.extend(block)
                    if len(output) > limit:
                        raise ValueError("Oversized PDF reply")
    if child.wait(timeout=deadline - time.monotonic()):
        raise ValueError("Unsupported PDF")
    return bytes(output)


def _decode(reply: bytes) -> tuple[str, ...]:
    count = int.from_bytes(reply[:2], "big")
    offset = 2
    pages = []
    budget = 1024 * 1024
    if not 1 <= count <= 256:
        raise ValueError("Invalid page count")
    for _ in range(count):
        start = offset + 4
        size = int.from_bytes(reply[offset:start], "big")
        if not 1 <= size <= min(65536, budget, len(reply) - start):
            raise ValueError("Invalid page size")
        end = start + size
        text = reply[start:end].decode()
        if not text.strip():
            raise ValueError("Blank page")
        pages.append(text)
        budget -= size
        offset = end
    if offset != len(reply):
        raise ValueError("Unexpected PDF output")
    return tuple(pages)


def extract(raw: bytes) -> tuple[str, ...]:
    worker = Path(__file__).with_name("pdf_worker.py")
    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-B", str(worker), "--extract"],
            cwd="/",
            env={},
            close_fds=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as child:
            try:
                return _decode(_exchange(child, raw))
            finally:
                if child.poll() is None:
                    child.kill()
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("PDF extraction unavailable") from None
