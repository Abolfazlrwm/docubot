"""Read Word body text without opening attachments or following relationships."""

import zlib
from typing import BinaryIO
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from apps.common.exceptions import PermanentProcessingError

MANIFEST = "[Content_Types].xml"
DOCUMENT = "word/document.xml"
MAIN_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
WORD_NAMESPACES = (
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
)
MAX_PARTS = 2048
MAX_MANIFEST_BYTES = 256 * 1024
MAX_ELEMENTS = 250_000
MAX_DEPTH = 128


class _WordTree(ElementTree.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.count = 0
        self.depth = 0

    def doctype(self, name, pubid, system):
        raise PermanentProcessingError(
            "DOCX files with a document type declaration are unsupported."
        )

    def start(self, tag, attrs):
        self.count += 1
        self.depth += 1
        if self.count > MAX_ELEMENTS or self.depth > MAX_DEPTH:
            raise PermanentProcessingError("The DOCX structure is too complex.")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _read_xml(archive: ZipFile, name: str) -> ElementTree.Element:
    parser = ElementTree.XMLParser(target=_WordTree())
    with archive.open(name) as part:
        return ElementTree.parse(part, parser=parser).getroot()


def _check_package(archive: ZipFile, max_size: int) -> None:
    names = archive.namelist()
    if len(names) > MAX_PARTS or len(names) != len(set(names)):
        raise PermanentProcessingError("The DOCX has too many parts or duplicate names.")
    if any(name.casefold().endswith("vbaproject.bin") for name in names):
        raise PermanentProcessingError("Save the document without macros.")

    for name, limit in ((MANIFEST, MAX_MANIFEST_BYTES), (DOCUMENT, max_size)):
        part = archive.getinfo(name)
        if part.flag_bits & 1 or part.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise PermanentProcessingError("Use an unencrypted DOCX with standard compression.")
        if part.file_size > limit:
            raise PermanentProcessingError("The expanded DOCX text or manifest is too large.")

    manifest = _read_xml(archive, MANIFEST)
    types = [
        item.get("ContentType")
        for item in manifest.findall(CONTENT_TYPES + "Override")
        if item.get("PartName") == "/" + DOCUMENT
    ]
    if manifest.tag != CONTENT_TYPES + "Types" or types != [MAIN_TYPE]:
        raise PermanentProcessingError("Use a Word document saved as DOCX.")


def read_docx(source: BinaryIO, *, max_size: int, metadata_only: bool = False) -> list[str]:
    """Check the package on upload; leave parsing the body to the worker."""
    try:
        with ZipFile(source) as archive:
            _check_package(archive, max_size)
            if metadata_only:
                return []
            root = _read_xml(archive, DOCUMENT)
    except (
        BadZipFile,
        LookupError,
        ValueError,
        OSError,
        EOFError,
        NotImplementedError,
        zlib.error,
        ElementTree.ParseError,
    ) as exc:
        raise PermanentProcessingError("The DOCX is incomplete or unreadable.") from exc

    for ns in WORD_NAMESPACES:
        if root.tag == ns + "document":
            body = root.find(ns + "body")
            if body is not None:
                return _body_pages(body, ns)
    raise PermanentProcessingError("The DOCX has no document body.")


def _body_pages(body: ElementTree.Element, ns: str) -> list[str]:
    # Word may split a word across styled runs. Only structural breaks add space.
    pages = []
    parts = []
    for node in body.iter():
        if node.tag == ns + "t":
            parts.append(node.text or "")
        elif node.tag in (ns + "p", ns + "cr"):
            parts.append("\n")
        elif node.tag == ns + "tab":
            parts.append("\t")
        elif node.tag == ns + "br":
            if node.get(ns + "type") == "page":
                pages.append("".join(parts))
                parts = []
            else:
                parts.append("\n")
        elif node.tag == ns + "pageBreakBefore" and node.get(ns + "val") not in (
            "0",
            "off",
            "false",
        ):
            current = "".join(parts)
            if current.strip():
                pages.append(current)
            parts = []
    pages.append("".join(parts))
    return pages
