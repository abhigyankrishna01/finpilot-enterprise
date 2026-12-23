"""Turns an uploaded file or email into plain text."""

import email
import email.policy
import io
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError


class UnsupportedDocument(ValueError):
    pass


@dataclass(frozen=True)
class Attachment:
    filename: str
    media_type: str
    content: bytes


def to_text(content: bytes, media_type: str) -> str:
    if media_type == "application/pdf" or content.startswith(b"%PDF-"):
        try:
            pages = PdfReader(io.BytesIO(content)).pages
            text = "\n".join(page.extract_text() or "" for page in pages)
        except (PyPdfError, ValueError) as exc:
            raise UnsupportedDocument("the PDF could not be read") from exc
        if not text.strip():
            raise UnsupportedDocument("the PDF has no text layer; run OCR on it first")
        return text
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedDocument("send a PDF with a text layer or a UTF-8 text file") from exc


def attachments(raw_email: bytes) -> tuple[str, list[Attachment]]:
    """Return the sender and every PDF or text attachment. The body is never an invoice."""
    message = email.message_from_bytes(raw_email, policy=email.policy.default)
    found = []
    for part in message.iter_attachments():
        if part.get_content_type() in ("application/pdf", "text/plain"):
            content = part.get_payload(decode=True)
            assert isinstance(content, bytes)
            name = part.get_filename() or "attachment"
            found.append(Attachment(name, part.get_content_type(), content))
    return str(message.get("From", "unknown")), found
