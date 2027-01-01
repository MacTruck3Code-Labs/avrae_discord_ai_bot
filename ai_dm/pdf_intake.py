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
