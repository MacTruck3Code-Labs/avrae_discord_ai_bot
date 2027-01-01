"""One document per isolated interpreter. No application imports or untrusted input before confinement."""

import ctypes
import errno
import io
import logging
import os
import resource
import sys
import warnings
import zlib

MIB = 1024 * 1024
MAX_PAGES = 256
MAX_OBJECTS = 4096


class Instruction(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("yes", ctypes.c_ubyte), ("no", ctypes.c_ubyte), ("k", ctypes.c_uint)]


class Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("instructions", ctypes.POINTER(Instruction))]


def limits():
    """Apply hard process limits before importing the pinned parser."""
    if sys.platform != "linux" or os.uname().machine != "x86_64" or len(os.listdir("/proc/self/task")) != 1:
        raise RuntimeError()
    for limit, value in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_AS, 256 * MIB),
        (resource.RLIMIT_CPU, 4),
        (resource.RLIMIT_FSIZE, 2),
    ):
        resource.setrlimit(limit, (value, value))
        if resource.getrlimit(limit) != (value, value):
            raise RuntimeError()


def confine():
    """Linux x86-64 classic BPF. Default deny, including paths, sockets, process creation and other ABIs."""
    if len(os.listdir("/proc/self/task")) != 1:
        raise RuntimeError()
    # Only stdin (pipe), stdout (bounded anonymous file or pipe) and stderr (/dev/null) survive startup.
    for fd in os.listdir("/proc/self/fd"):
        if int(fd) > 2:
            os.closerange(int(fd), int(fd) + 1)
    resource.setrlimit(resource.RLIMIT_NOFILE, (3, 3))
    if resource.getrlimit(resource.RLIMIT_NOFILE) != (3, 3):
        raise RuntimeError()
    load_word, equal, ret = 0x20, 0x15, 0x06
    allow, deny = 0x7FFF0000, 0x00050000 | errno.EPERM
    rules = [
        Instruction(load_word, 0, 0, 4),  # seccomp_data.arch
        Instruction(equal, 1, 0, 0xC000003E),  # AUDIT_ARCH_X86_64
        Instruction(ret, 0, 0, deny),
        Instruction(load_word, 0, 0, 0),  # seccomp_data.nr
    ]
    # read/write/close/fstat/lseek, memory management, signals, getpid, exit, futex, clock, exit_group, getrandom
    for syscall in (0, 1, 3, 5, 8, 9, 10, 11, 12, 13, 14, 15, 25, 28, 39, 60, 202, 228, 231, 318):
        rules.extend((Instruction(equal, 0, 1, syscall), Instruction(ret, 0, 0, allow)))
    rules.append(Instruction(ret, 0, 0, deny))
    program = Program(len(rules), (Instruction * len(rules))(*rules))
    prctl = ctypes.CDLL(None).prctl
    if prctl(38, 1, 0, 0, 0) or prctl(22, 2, ctypes.byref(program), 0, 0):  # NO_NEW_PRIVS, SECCOMP_MODE_FILTER
        raise RuntimeError()


def require(condition):
    if not condition:
        raise ValueError()


class RejectWarning(logging.Handler):
    def emit(self, record):
        raise ValueError()


class Streams:
    """Constrain the pinned reader's decoder before even the trailer can trigger lazy stream resolution."""

    def __init__(self):
        self.remaining = 8 * MIB

    def decode(self, stream):
        require(stream.get("/Filter") in ("/FlateDecode", ["/FlateDecode"]) and "/DecodeParms" not in stream)
        decoder = zlib.decompressobj()
        data = decoder.decompress(stream._data, min(self.remaining, 2 * MIB) + 1)
        require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
        require(len(data) <= min(self.remaining, 2 * MIB))
        self.remaining -= len(data)
        return data


# Descriptive metadata, simple page trees and text resources only. No annotations, forms, actions, embedded
# files, external streams, JavaScript, images, object streams, incremental revisions or unknown extensions.
KEYS = frozenset(
    """/Root /Size /ID /Info /Title /Author /Subject /Keywords /Creator /Producer /CreationDate /ModDate /Trapped
    /Type /Subtype /Version /Pages /Parent /Kids /Count /MediaBox /CropBox /Rotate /Resources /Contents /ProcSet
    /Font /BaseFont /Name /Encoding /FirstChar /LastChar /Widths /Length /Filter""".split()
)


def check_objects(reader):
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, StreamObject

    require(not reader.xref_objStm and sum(map(len, reader.xref.values())) <= MAX_OBJECTS)
    pending = [(reader.trailer, False)]
    for generation, offsets in reader.xref.items():
        for number in offsets:
            if not reader.xref_free_entry.get(generation, {}).get(number):
                pending.append((reader.get_object(IndirectObject(number, generation, reader)), False))

    streams = set()
    budget = 65536
    while pending:
        obj, fonts = pending.pop()
        budget -= 1
        require(budget >= 0)
        if isinstance(obj, IndirectObject):
            require(obj.idnum in reader.xref.get(obj.generation, {}))
        elif isinstance(obj, DictionaryObject):
            if isinstance(obj, StreamObject):
                require(set(obj) <= {"/Length", "/Filter"})
                streams.add(id(obj))
            if fonts:
                require(
                    all(
                        isinstance(value, IndirectObject) and value.get_object().get("/Type") == "/Font"
                        for value in obj.values()
                    )
                )
            else:
                require(set(obj) <= KEYS)
            if "/Type" in obj:
                require(obj["/Type"] in ("/Catalog", "/Pages", "/Page", "/Font"))
            if "/Subtype" in obj:
                require(obj["/Subtype"] == "/Type1" and obj.get("/Type") == "/Font")
            for name, value in obj.items():
                pending.append((value, name == "/Font" and not fonts))
        elif isinstance(obj, ArrayObject):
            pending.extend((value, False) for value in obj)
        elif isinstance(obj, NameObject):
            require(obj not in ("/JavaScript", "/Action", "/EmbeddedFile", "/Launch", "/Filespec"))
    return streams


# Restrict the parsed content language to text, placement and color. Reject inline images,
# form calls, unknown operators and unbalanced text/graphics contexts.
OPERATORS = frozenset(b"BT ET Tj TJ Tf Tm Td TD TL T* Tc Tw Tz Ts ' \" q Q cm g G rg RG k K".split())


def check_operations(operations):
    require(0 < len(operations) <= 20000)
    depth = 0
    in_text = False
    for operands, op in operations:
        require(op in OPERATORS)
        if op == b"BT":
            require(not in_text and not operands)
            in_text = True
        elif op == b"ET":
            require(in_text and not operands)
            in_text = False
        elif op in (b"Tj", b"TJ", b"'", b'"'):
            require(in_text and operands)
        elif op in (b"q", b"Q"):
            depth += 1 if op == b"q" else -1
            require(0 <= depth <= 64)
    require(not in_text and depth == 0)


def inspect_pdf(raw: bytes) -> list[bytes]:
    import pypdf
    from pypdf.generic import ArrayObject, NumberObject, StreamObject

    class Reader(pypdf.PdfReader):
        def _handle_encryption(self, password):
            raise ValueError()  # Do not attempt even the empty password.

    require(raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF"))
    reader = Reader(
        io.BytesIO(raw),
        strict=True,
        xref_stream_maximum_entries=MAX_OBJECTS,
        xref_rebuild_maximum_entries=0,
        root_object_recovery_limit=0,
    )
    require(not reader.is_encrypted)
    streams = check_objects(reader)
    count = reader.root_object["/Pages"]["/Count"]
    require(isinstance(count, NumberObject) and 1 <= count <= MAX_PAGES and len(reader.pages) == count)
    remaining = 8 * MIB
    output = MIB
    pages = []
    for page in reader.pages:
        contents = page["/Contents"]
        for item in contents if isinstance(contents, ArrayObject) else (contents,):
            stream = item.get_object()
            require(isinstance(stream, StreamObject))
            streams.discard(id(stream))
            size = len(stream.get_data())
            require(size <= min(remaining, 2 * MIB))
            remaining -= size
        check_operations(page.get_contents().operations)
        text = page.extract_text()
        encoded = text.encode("utf-8")
        size = len(encoded)
        require(text.strip() and size <= min(output, 65536))
        output -= size
        pages.append(encoded)
    require(not streams)
    return pages


def main():
    limits()
    import pypdf
    from pypdf import filters

    require(pypdf.__version__ == "7.4.2")
    # Preload codecs before all file opens are forbidden.
    for encoding in ("utf-16-be", "utf-16-le", "charmap", "cp1252", "mac_roman", "latin-1"):
        "".encode(encoding)
    logging.getLogger("pypdf").addHandler(RejectWarning(logging.WARNING))
    warnings.simplefilter("error")
    filters.decode_stream_data = Streams().decode
    confine()
    data = sys.stdin.buffer.read(32 * MIB + 1)
    require(0 < len(data) <= 32 * MIB)
    pages = inspect_pdf(data)
    require(os.write(1, len(pages).to_bytes(2, "big")) == 2)
    if sys.argv[1:] == ["--extract"]:
        for page in pages:
            frame = len(page).to_bytes(4, "big") + page
            require(os.write(1, frame) == len(frame))


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        os._exit(1)
