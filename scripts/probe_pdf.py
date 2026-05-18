#!/usr/bin/env python
"""Probe a PDF before chapter-level Markdown splitting."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any


CHAPTER_RE = re.compile(
    "^\\s*(\\u7b2c\\s*[\\u4e00\\u4e8c\\u4e09\\u56db\\u4e94\\u516d\\u4e03\\u516b"
    "\\u4e5d\\u5341\\u767e\\u5343\\u4e07\\u96f6\\u3007\\u4e240-9\\uff10-\\uff19]+\\s*\\u7ae0|"
    r"(chapter|chap\.?)\s+[0-9ivxlcdm]+|"
    r"\d+(?:\.\d+)?\s+.{2,90})",
    re.IGNORECASE,
)


def require_pymupdf():
    try:
        import fitz  # type: ignore

        return fitz
    except ImportError:
        print(
            "Missing dependency: PyMuPDF. Install with: python -m pip install pymupdf pymupdf4llm",
            file=sys.stderr,
        )
        raise SystemExit(2)


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def count_tables(page: Any) -> int:
    try:
        finder = page.find_tables()
        tables = getattr(finder, "tables", finder)
        return len(tables or [])
    except Exception:
        return 0


def iter_line_candidates(page: Any, page_no: int) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    try:
        page_dict = page.get_text("dict", sort=True)
    except Exception:
        return lines

    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = clean_text("".join(span.get("text", "") for span in spans))
            if not text or len(text) > 140:
                continue
            sizes = [float(span.get("size", 0)) for span in spans if span.get("size")]
            if not sizes:
                continue
            fonts = " ".join(str(span.get("font", "")) for span in spans)
            max_size = max(sizes)
            if CHAPTER_RE.search(text) or max_size >= 15 or re.search(r"bold|heavy|black", fonts, re.I):
                lines.append(
                    {
                        "page": page_no,
                        "text": text,
                        "max_font_size": round(max_size, 2),
                        "bold": bool(re.search(r"bold|heavy|black", fonts, re.I)),
                    }
                )
    return lines


def probe(pdf_path: Path, max_candidates: int) -> dict[str, Any]:
    fitz = require_pymupdf()
    doc = fitz.open(pdf_path)

    page_stats: list[dict[str, Any]] = []
    chapter_candidates: list[dict[str, Any]] = []
    text_pages = 0
    total_chars = 0
    suspected_scanned_pages: list[int] = []

    for idx, page in enumerate(doc, start=1):
        text = page.get_text("text", sort=True) or ""
        char_count = len(clean_text(text))
        image_count = len(page.get_images(full=True))
        table_count = count_tables(page)
        total_chars += char_count
        if char_count >= 40:
            text_pages += 1
        if char_count < 40 and image_count > 0:
            suspected_scanned_pages.append(idx)
        page_stats.append(
            {
                "page": idx,
                "text_chars": char_count,
                "images": image_count,
                "table_candidates": table_count,
                "suspected_scanned": idx in suspected_scanned_pages,
            }
        )
        if len(chapter_candidates) < max_candidates:
            chapter_candidates.extend(iter_line_candidates(page, idx))
            chapter_candidates = chapter_candidates[:max_candidates]

    outline = [
        {"level": int(level), "title": clean_text(title), "page": int(page_no)}
        for level, title, page_no in doc.get_toc(simple=True)
    ]

    chars_per_page = [entry["text_chars"] for entry in page_stats]
    average_chars = round(total_chars / max(len(doc), 1), 2)
    median_chars = round(statistics.median(chars_per_page), 2) if chars_per_page else 0

    return {
        "source_pdf": str(pdf_path.resolve()),
        "page_count": len(doc),
        "outline_count": len(outline),
        "outline": outline,
        "extractable_text_ratio": round(text_pages / max(len(doc), 1), 3),
        "average_text_chars_per_page": average_chars,
        "median_text_chars_per_page": median_chars,
        "suspected_scanned_pages": suspected_scanned_pages,
        "total_images": sum(entry["images"] for entry in page_stats),
        "total_table_candidates": sum(entry["table_candidates"] for entry in page_stats),
        "chapter_candidates": chapter_candidates,
        "page_stats": page_stats,
        "warnings": build_warnings(len(doc), text_pages, suspected_scanned_pages, outline),
    }


def build_warnings(
    page_count: int,
    text_pages: int,
    suspected_scanned_pages: list[int],
    outline: list[dict[str, Any]],
) -> list[str]:
    warnings: list[str] = []
    if not outline:
        warnings.append("No PDF outline/bookmarks found; splitter will infer chapters from headings.")
    if page_count and text_pages / page_count < 0.6:
        warnings.append("Low extractable text ratio; this PDF may need OCR or an enhanced pipeline.")
    if suspected_scanned_pages:
        warnings.append(
            "Pages with low text and images may be scanned: "
            + ", ".join(str(page) for page in suspected_scanned_pages[:20])
        )
    return warnings


def main() -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Probe a PDF for chapter-splitting readiness.")
    parser.add_argument("pdf", type=Path, help="Input PDF path")
    parser.add_argument("--json-out", type=Path, help="Optional path for JSON output")
    parser.add_argument("--max-candidates", type=int, default=40, help="Maximum heading candidates to include")
    args = parser.parse_args()

    if not args.pdf.exists():
        print(f"PDF not found: {args.pdf}", file=sys.stderr)
        return 1

    result = probe(args.pdf, args.max_candidates)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    print(payload)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(payload + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
