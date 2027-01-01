# ADR 0005 — Local text PDF intake

**Accepted by Clarence for issue #19.** Use pypdf 7.4.2, BSD-3-Clause, for
local processing of text PDFs only. No extras, hosted conversion, OCR,
decryption or network access. This decision covers intake and page references.
It grants no rights to a book and confers no approval or activation.

## Distribution and notices

The [PyPI release](https://pypi.org/project/pypdf/7.4.2/) and the downloaded
[wheel](https://files.pythonhosted.org/packages/22/9e/d1dfa9f3fe72390050fff365c34137aab93f9d46771046fdd33ba0281ada/pypdf-7.4.2-py3-none-any.whl)
identify pypdf 7.4.2, Python >=3.10 and BSD-3-Clause. The SHA-256 of
`pypdf-7.4.2-py3-none-any.whl` matched the [distribution metadata](https://pypi.org/pypi/pypdf/7.4.2/json)
at `50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7`.
The [license and notices](../licenses/pypdf-7.4.2.txt) are copied from
the wheel. Retain these notices with distributions. On Python 3.10 the
reader requires typing_extensions >=4.0, already pinned to 4.16.0 in the
self-host lock. The wheel imported and ran on CPython 3.10.22.

Pin the same version in [requirements](../../requirements.txt),
[self-host input](../../docker/selfhost/requirements.in) and
[self-host lock](../../docker/selfhost/requirements.lock). The alternative
system extractor would introduce separate native packaging and licensing.
Changing the parser requires revisiting the pinned stream decoding hook,
encryption rejection and sandbox tests.

## Execution boundary

The [parent](../../ai_dm/pdf_intake.py) uses the current interpreter in
isolated mode, an empty environment, closed inherited descriptors and a
fixed working directory. Only the original arrives on stdin. No URL, source
metadata, credentials, shell, real file path or application state goes to the
[worker](../../ai_dm/pdf_worker.py). The installed interpreter, dependencies,
worker and OS are trusted. The worker limits resources, loads the pinned code
and codecs, checks there is only one thread and installs a Linux x86-64
[seccomp filter](https://docs.kernel.org/userspace-api/seccomp_filter.html)
with no new privileges before reading any input. Its syscall allowlist permits
basic I/O on the three remaining descriptors, memory, signals, timing and
process exit. File opens, sockets, process creation and execution are denied.
The two-byte result is a page count in an anonymous temporary file. Stderr
goes to the null device. The parent accepts only a successful exit and an
exactly sized result within range.

Hard limits are 256 MiB address space, four CPU seconds, three descriptors,
two bytes of file output and no core dumps. The parent kills and reaps a
worker after eight seconds. A missing prerequisite, unsupported platform,
failed restriction, warning, invalid input, timeout, resource exhaustion or
unexpected output fails intake before publication. No less restricted retry.
No new service or privileged container configuration is required.

## Profile and consequences

Use the strict reader, check cross-referenced objects and parsed content
operators, and require nonblank extractable text on every page. Only plain
or single Flate streams without parameters are accepted. The worker replaces
the pinned reader's decoder inside that one process before constructing the
reader, so even early lazy decodes consume the same expansion budget. The
bounded zlib decoder requires a complete stream without trailing data.
There is no decryption attempt, recovery converter or general PDF support.

See the [operator limits and test evidence](../M4_INGESTION.md#text-pdf-profile).
A successful inspection does not establish that a PDF is safe to render or
that every extracted character is correct. Only protected bytes, their hash
and one-based references persist. Later extraction must preserve isolation.
