"""Isolated Mac entry point. Run python -I -B tests/openrouter_check.py from the reviewed checkout."""

import asyncio
import fcntl
import json
import logging
import os
import re
import stat
import subprocess
import sys
import termios
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from time import time

ROOT = Path(__file__).resolve().parents[1]


def clean_revision() -> str:
    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "core.fsmonitor=false", *args], stderr=subprocess.DEVNULL, text=True, timeout=10
        ).strip()

    if Path.cwd() != ROOT or git("rev-parse", "--show-toplevel") != str(ROOT):
        raise ValueError()
    sha = git("rev-parse", "--verify", "HEAD")
    if not re.fullmatch("[0-9a-f]{40}", sha) or git("rev-parse", "--abbrev-ref", "HEAD") != "HEAD":
        raise ValueError()
    if git("status", "--porcelain", "--ignored", "--untracked-files=all"):
        raise ValueError()
    return sha


def confirm(sha: str) -> bool:
    phrase = "SEND " + sha[:12]
    print(
        f"Reviewed revision {sha}\nSend synthetic Avrae requests to OpenRouter and Decart "
        f"(z-ai/glm-5.3:free, up to 20 posts). Type {phrase} to consent.",
        file=sys.stderr,
        flush=True,
    )
    return sys.stdin.readline(80) == phrase + "\n"


def hidden_key() -> str:
    # Never fall back to an echoed read. Flush any input queued before the prompt.
    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    hidden = original.copy()
    hidden[3] &= ~termios.ECHO
    try:
        termios.tcsetattr(fd, termios.TCSAFLUSH, hidden)
        if termios.tcgetattr(fd)[3] & termios.ECHO:
            raise ValueError()
        print("Dedicated temporary OpenRouter key (hidden)", file=sys.__stderr__, flush=True)
        line = os.read(fd, 256)
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, original)
    if not re.fullmatch(rb"sk-or-v1-[A-Za-z0-9_-]{32,200}\n", line):
        raise ValueError()
    return line[:-1].decode("ascii")


@contextmanager
def rate_guard():
    # One Mac user, including concurrent checkouts. Store only the cooldown timestamp.
    path = Path.home() / "Library/Caches/avrae-openrouter.cooldown"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError()
        if info.st_size and time() - info.st_mtime < 60:
            raise BlockingIOError()
        lock.write(b"1")
        lock.flush()
        try:
            yield
        finally:
            os.utime(fd, None)


def main(args: list[str]) -> dict:
    if args not in ([], ["--send-free"]):
        return {"status": "invalid_options"}
    if args and (
        sys.platform != "darwin"
        or {"GITHUB_ACTIONS", "CI", "SSH_CONNECTION", "SSH_TTY"}.intersection(os.environ)
        or not all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr))
    ):
        return {"status": "local_mac_terminal_required"}
    try:
        sha = clean_revision()
    except Exception:
        return {"status": "clean_detached_checkout_required"}
    if args and not confirm(sha):
        return {"status": "cancelled"}
    result = dict(revision=sha, real_model="NOT VERIFIED", http_attempts=0)
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        from tests.unit import model_acceptance as harness, openrouter_probe

        if args:
            try:
                with rate_guard():
                    asyncio.run(openrouter_probe.run(result, hidden_key))
            except BlockingIOError:
                result["status"] = "cooldown"
        else:
            report = asyncio.run(harness.offline())
            result.update(status="offline_ok" if harness.checks_passed(report) else "offline_failed", harness=report)
        if clean_revision() != sha:
            result["status"] = "revision_changed"
    return result


def cli() -> int:
    try:
        if sys.version_info[:2] != (3, 10) or not sys.flags.isolated or not sys.dont_write_bytecode:
            raise ValueError()
        # Keep inherited service settings, proxy configuration and TLS tracing out of fixture imports.
        for name in list(os.environ):
            if name not in ("CI", "GITHUB_ACTIONS", "SSH_CONNECTION", "SSH_TTY"):
                del os.environ[name]
        os.environ["PATH"] = "/usr/bin:/bin"
        sys.path.insert(0, str(ROOT))
        logging.disable(logging.CRITICAL)
        result = main(sys.argv[1:])
    except (Exception, KeyboardInterrupt, asyncio.CancelledError):
        result = {"status": "aborted_or_missing_prerequisites"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in ("offline_ok", "suite_passed") else 1


if __name__ == "__main__":
    raise SystemExit(cli())
