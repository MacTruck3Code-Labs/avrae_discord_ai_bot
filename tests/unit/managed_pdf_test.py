"""T20 PDF profile and real worker confinement. No remote resources or production paths."""

import errno
import hashlib
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ai_dm import pdf_intake, pdf_worker
from ai_dm.ingestion import inspect_source, MIB
from tests.selfhost.persistence import synthetic_pdf


class TextPDF(unittest.TestCase):
    def test_real_reader_paged_text(self):
        for compressed in (False, True):
            raw = synthetic_pdf(compressed=compressed)
            source = inspect_source(raw, "pdf")
            self.assertEqual(source.pages, (1, 2))
            self.assertEqual(source.size, len(raw))
            self.assertEqual(source.sha256, hashlib.sha256(raw).hexdigest())
        with patch.object(pdf_intake, "pages") as worker:
            with self.assertRaises(ValueError):
                inspect_source(raw, "pdf", "0" * 64)
            worker.assert_not_called()

    def test_unsupported_input_is_never_echoed(self):
        for options in (
            dict(image=True),
            dict(blank=True),
            dict(action=True),
            dict(payload=True),
            dict(encrypted=True),
            dict(pages=257),
            dict(pages=1, padding=2 * MIB),
            dict(letters=65537),
        ):
            with self.subTest(options), self.assertRaisesRegex(ValueError, "^Unsupported PDF$"):
                inspect_source(synthetic_pdf(**options), "pdf")
        raw = synthetic_pdf()
        for broken in (b"%PDF-1.7\nprivate diagnostic", raw[:-12], raw + b"PK\x03\x04", b"PK\x03\x04" + raw):
            with self.assertRaisesRegex(ValueError, "^Unsupported PDF$"):
                inspect_source(broken, "pdf")

    def test_aggregate_expansion_budget(self):
        import zlib
        from pypdf.generic import DecodedStreamObject

        stream = DecodedStreamObject()
        stream.set_data(b" " * (2 * MIB))
        compressed = stream.flate_encode()
        budget = pdf_worker.Streams()
        for _ in range(4):
            self.assertEqual(len(budget.decode(compressed)), 2 * MIB)
        with self.assertRaises(ValueError):
            budget.decode(compressed)
        compressed._data = zlib.compress(b"partial")[:-1]
        with self.assertRaises(ValueError):
            pdf_worker.Streams().decode(compressed)


class Confinement(unittest.TestCase):
    def probe(self, code, timeout=10):
        # Trusted test code is injected only into a fresh child, never selected by an upload.
        script = (
            "import errno, os, resource, runpy, socket\n"
            f"ns=runpy.run_path({pdf_worker.__file__!r})\n"
            "ns['limits']()\n"
            "ns['confine']()\n" + code
        )
        with tempfile.TemporaryFile() as out:
            return subprocess.run(
                [sys.executable, "-I", "-B", "-c", script],
                env={},
                cwd="/",
                close_fds=True,
                input=b"",
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
            ).returncode

    def test_kernel_denies_file_and_socket_and_memory_overrun(self):
        with tempfile.NamedTemporaryFile() as sentinel:
            script = f"""
for operation in (lambda: os.open({sentinel.name!r},os.O_RDONLY),socket.socket):
    try:
        operation()
    except OSError as exc:
        assert exc.errno == {errno.EPERM}
    else:
        raise AssertionError()
try:
    bytearray(300*1024*1024)
except MemoryError:
    os._exit(0)
os._exit(1)
"""
            self.assertEqual(self.probe(script), 0)

    def test_cpu_limit_stops_worker(self):
        self.assertEqual(self.probe("while True: pass\n", timeout=25), -signal.SIGKILL)

    def test_parent_enforces_deadline_and_scrubs_environment(self):
        run = subprocess.run
        with patch.dict(os.environ, {"SYNTHETIC_PRIVATE": "hidden"}):

            def delayed(args, **kwargs):
                self.assertEqual(kwargs["env"], {})
                self.assertTrue(kwargs["close_fds"])
                self.assertEqual(kwargs["timeout"], 8)
                self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
                kwargs["timeout"] = 0.2
                return run([*args[:-1], "-c", "import time; time.sleep(5)"], **kwargs)

            with patch.object(subprocess, "run", delayed), self.assertRaisesRegex(ValueError, "inspection unavailable"):
                inspect_source(b"private diagnostic", "pdf")

    def test_failed_or_malformed_reply_is_rejected(self):
        for status, output in ((1, b"\x00\x01"), (-signal.SIGKILL, b""), (0, b""), (0, b"\xff\xff"), (0, b"\x00\x02x")):

            def failed(args, **kwargs):
                kwargs["stdout"].write(output)
                return subprocess.CompletedProcess(args, status)

            with patch.object(subprocess, "run", failed), self.assertRaises(ValueError):
                inspect_source(b"ignored", "pdf")


class ExtractText(unittest.TestCase):
    def test_confined_extraction_and_rejection(self):
        for compressed in (True, False):
            self.assertEqual(pdf_intake.extract(synthetic_pdf(compressed=compressed)), ("Glass tide 1", "Glass tide 2"))
        for options in (dict(action=True), dict(encrypted=True), dict(blank=True), dict(letters=65537)):
            with self.assertRaisesRegex(ValueError, "^PDF extraction unavailable$"):
                pdf_intake.extract(synthetic_pdf(**options))

    def test_bounded_frames(self):
        frame = b"\x00\x00\x00\x01a"
        for reply in (
            b"",
            b"\x00\x01" + frame[:-1],
            b"\x00\x01" + frame * 2,
            b"\x00\x02" + frame,
            b"\x00\x01" + frame[:-1] + b"\xff",
            b"\x00\x11" + (b"\x00\x01\x00\x00" + b"x" * 65536) * 17,
        ):
            with self.assertRaises(ValueError):
                pdf_intake._decode(reply)

    def test_failing_pipe_kills_and_reaps_worker(self):
        with patch.object(pdf_intake, "_exchange", side_effect=TimeoutError) as exchange, self.assertRaises(ValueError):
            pdf_intake.extract(b"untrusted")
        self.assertIsNotNone(exchange.call_args.args[0].returncode)
