"""Tests for services/pdf_converter.py."""

from __future__ import annotations

import io
import pytest

from services.pdf_converter import PDFError, pdf_to_image


def _make_blank_pdf() -> bytes:
    """Create a minimal valid single-page PDF in memory."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 72), "Test timetable content", fontsize=12)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


def _make_multi_page_pdf(pages: int = 3) -> bytes:
    """Create a multi-page PDF."""
    import pymupdf

    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 72), f"Page {i + 1}", fontsize=12)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


class TestPdfToImage:
    def test_converts_blank_pdf(self):
        pdf_bytes = _make_blank_pdf()
        image_bytes, mime = pdf_to_image(pdf_bytes)
        assert mime == "image/jpeg"
        assert len(image_bytes) > 0
        assert image_bytes[:3] == b"\xff\xd8\xff"  # JPEG magic bytes

    def test_multi_page_uses_first_page(self):
        pdf_bytes = _make_multi_page_pdf(3)
        image_bytes, mime = pdf_to_image(pdf_bytes)
        assert mime == "image/jpeg"
        assert len(image_bytes) > 0

    def test_empty_pdf_raises(self):
        with pytest.raises(PDFError, match="Empty PDF"):
            pdf_to_image(b"")

    def test_garbage_input_raises(self):
        with pytest.raises(PDFError, match="Could not open"):
            pdf_to_image(b"this is not a pdf")

    def test_custom_dpi(self):
        pdf_bytes = _make_blank_pdf()
        low, _ = pdf_to_image(pdf_bytes, dpi=72)
        high, _ = pdf_to_image(pdf_bytes, dpi=300)
        assert len(high) > len(low)
