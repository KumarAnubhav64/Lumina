"""Convert a PDF file (bytes) to a JPEG image for the vision pipeline.

Telegram sends PDFs as Document objects — not photos — so they cannot go
through the existing photo → vision flow directly.  This module renders the
first page of a PDF to a JPEG image that the vision model can process.

Uses PyMuPDF (pymupdf/fitz) which is pure-Python and has no system-level
dependencies (no poppler, no ghostscript).
"""

from __future__ import annotations

import io


class PDFError(Exception):
    """User-facing failure converting a PDF page to an image."""


def pdf_to_image(pdf_bytes: bytes, *, dpi: int = 200) -> tuple[bytes, str]:
    """Render the first page of *pdf_bytes* to a JPEG image.

    Returns ``(image_bytes, "image/jpeg")``.

    Raises ``PDFError`` on any failure (corrupt PDF, zero pages, render error).
    """
    if not pdf_bytes:
        raise PDFError("Empty PDF file.")

    try:
        import pymupdf  # fitz
    except ImportError as exc:
        raise PDFError(
            "PDF support requires pymupdf. Install it with: uv pip install pymupdf"
        ) from exc

    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PDFError(f"Could not open the PDF: {exc}") from exc

    try:
        if doc.page_count == 0:
            raise PDFError("The PDF has no pages.")
        page = doc.load_page(0)
        mat = pymupdf.Matrix(dpi / 72, dpi / 72)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        jpeg_bytes = pix.tobytes("jpeg")
        return jpeg_bytes, "image/jpeg"
    except PDFError:
        raise
    except Exception as exc:
        raise PDFError(f"Failed to render the PDF page: {exc}") from exc
    finally:
        doc.close()
