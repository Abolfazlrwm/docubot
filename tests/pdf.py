"""Helpers to build tiny but valid PDFs for tests."""


def build_pdf(text: str | None) -> bytes:
    """Build a one-page PDF whose content stream draws `text` (ASCII only).

    Pass None for a blank page (mimics a scanned PDF with no text layer).
    """
    return build_multipage_pdf([text])


def build_multipage_pdf(pages: list[str | None]) -> bytes:
    """Build a PDF with one page per entry; None entries are blank pages."""
    count = len(pages)
    # Object layout: 1 catalog, 2 pages tree, 3 font, then (page, content) pairs.
    page_refs = " ".join(f"{4 + 2 * index} 0 R" for index in range(count))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{page_refs}] /Count {count} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, text in enumerate(pages):
        if text is not None:
            safe = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            lines = " ".join(f"({line}) Tj T*" for line in safe.split("\n"))
            stream = f"BT /F1 12 Tf 14 TL 72 720 Td {lines} ET".encode("ascii")
        else:
            stream = b""
        content_ref = 5 + 2 * index
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_ref} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    pdf = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_offset = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n".encode()
    pdf += b"0000000000 65535 f \n"
    for offset in offsets:
        pdf += f"{offset:010d} 00000 n \n".encode()
    pdf += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return pdf
