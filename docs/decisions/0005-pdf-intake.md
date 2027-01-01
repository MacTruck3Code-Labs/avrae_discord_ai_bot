# ADR 0005 — Text PDF intake needs a parser decision

**Proposed only.** M4.2 rejects all PDFs. Neither runtime manifest pins a PDF reader.
Pillow's image support and handwritten searches for PDF text operators cannot
establish page order, text availability or the absence of active content.

The decision for the owner is whether to admit a pinned Python PDF reader
(for example pypdf) or a packaged system extractor (for example Poppler).
The first fits the existing dependency lock. The second adds native packaging
and needs a reliable way to inspect document features in addition to text.
Either option needs separate license, version, security and resource-isolation
approval. Deferral keeps the current rejection and the supported local formats.

Before enabling an approved option, isolate parsing from credentials and network,
limit input, memory, expanded streams, CPU, wall time, pages and output, and
refuse encrypted files, actions, embedded payloads, malformed documents and
image-only input. Verify exact original bytes and page numbers with original
multi-page fixtures, including compressed text. No OCR, external conversion or
automatic activation. No dependency or parser has been adopted by this proposal.
