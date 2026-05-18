#!/usr/bin/env python
"""Split a copyable-text PDF into chapter-level Markdown files."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


DEFAULT_CHAPTER_PATTERN = (
    "^\\s*(\\u7b2c\\s*[\\u4e00\\u4e8c\\u4e09\\u56db\\u4e94\\u516d\\u4e03\\u516b"
    "\\u4e5d\\u5341\\u767e\\u5343\\u4e07\\u96f6\\u3007\\u4e240-9\\uff10-\\uff19]+\\s*\\u7ae0|"
    r"(chapter|chap\.?)\s+[0-9ivxlcdm]+|"
    r"\d+(?:\.\d+)?\s+.{2,90})"
)
MATH_SYMBOLS = "=\u2211\u222b\u221a\u00b1\u00d7\u00f7\u2264\u2265\u2248\u2260\u221e\u2202\u2206\u2207"
MATH_HINT_RE = re.compile(f"[{re.escape(MATH_SYMBOLS)}]|[A-Za-z0-9]\\s*[+\\-*/^]\\s*[A-Za-z0-9]")
MATH_COUNT_CHARS = set(MATH_SYMBOLS + "+-*/^")
CHINESE_TEXT_RE = re.compile("[\u4e00-\u9fff]")
CAPTION_RE = re.compile("^(?:\\s*(?:fig(?:ure)?|table)\\s*[\\d.]+|\\s*[\\u56fe\\u8868]\\s*[\\d.]+)", re.I)
LINK_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


@dataclass
class Chapter:
    title: str
    page_start: int
    page_end: int
    detection: str
    warnings: list[str] = field(default_factory=list)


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


def import_pymupdf4llm():
    try:
        import pymupdf4llm  # type: ignore

        return pymupdf4llm
    except ImportError:
        return None


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def safe_filename(value: str, fallback: str) -> str:
    text = clean_text(value).lower()
    text = re.sub(r"[\\/:*?\"<>|#%&{}$!'@+`=]", " ", text)
    text = re.sub(r"\s+", "-", text).strip(".-_")
    return text[:80] or fallback


def output_relative(path: Path, output_root: Path) -> str:
    return path.resolve().relative_to(output_root.resolve()).as_posix()


def link_relative(path: Path, markdown_file: Path) -> str:
    return Path(os.path.relpath(Path(path).resolve(), markdown_file.parent.resolve())).as_posix()


def unique_chapters(entries: Iterable[Chapter], page_count: int) -> list[Chapter]:
    seen: set[tuple[int, str]] = set()
    cleaned: list[Chapter] = []
    for entry in sorted(entries, key=lambda item: (item.page_start, item.title.lower())):
        if entry.page_start < 1 or entry.page_start > page_count:
            continue
        key = (entry.page_start, clean_text(entry.title).lower())
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(entry)

    if not cleaned:
        return [Chapter("Full Document", 1, page_count, "fallback", ["No chapter boundaries detected."])]

    ranges: list[Chapter] = []
    if cleaned[0].page_start > 1:
        ranges.append(Chapter("Front Matter", 1, cleaned[0].page_start - 1, "front-matter"))

    for index, entry in enumerate(cleaned):
        next_start = cleaned[index + 1].page_start if index + 1 < len(cleaned) else page_count + 1
        start = entry.page_start
        end = min(max(start, next_start - 1), page_count)
        ranges.append(Chapter(entry.title, start, end, entry.detection, entry.warnings))

    return ranges


def chapters_from_ranges_json(path: Path, page_count: int) -> list[Chapter]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("--ranges-json must contain a JSON list")

    chapters: list[Chapter] = []
    for index, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise ValueError("Each range entry must be an object")
        title = clean_text(str(item.get("title") or f"Chapter {index}"))
        start = int(item.get("page_start", item.get("start")))
        end = int(item.get("page_end", item.get("end", start)))
        if start < 1 or end < start or end > page_count:
            raise ValueError(f"Invalid page range for {title}: {start}-{end}")
        chapters.append(Chapter(title, start, end, "user-ranges"))
    return chapters


def select_outline_entries(toc: list[list[Any]], chapter_re: re.Pattern[str]) -> list[Chapter]:
    if not toc:
        return []

    outline = [
        (int(level), clean_text(str(title)), int(page_no))
        for level, title, page_no in toc
        if clean_text(str(title)) and int(page_no) > 0
    ]
    chapter_like = [
        Chapter(title, page_no, page_no, "outline")
        for _level, title, page_no in outline
        if chapter_re.search(title)
    ]
    if len(chapter_like) >= 2:
        return chapter_like

    by_level: dict[int, list[Chapter]] = {}
    for level, title, page_no in outline:
        by_level.setdefault(level, []).append(Chapter(title, page_no, page_no, "outline"))
    for level in sorted(by_level):
        if len(by_level[level]) >= 2:
            return by_level[level]
    if outline:
        level, title, page_no = outline[0]
        return [Chapter(title or f"Outline Level {level}", page_no, page_no, "outline")]
    return []


def iter_heading_lines(doc: Any) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for page_no, page in enumerate(doc, start=1):
        try:
            page_dict = page.get_text("dict", sort=True)
        except Exception:
            continue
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
                bbox = line.get("bbox") or block.get("bbox") or [0, 0, 0, 0]
                lines.append(
                    {
                        "page": page_no,
                        "text": text,
                        "max_size": max(sizes),
                        "bold": bool(re.search(r"bold|heavy|black", fonts, re.I)),
                        "y": float(bbox[1]),
                    }
                )
    return lines


def chapters_from_headings(doc: Any, chapter_re: re.Pattern[str]) -> list[Chapter]:
    lines = iter_heading_lines(doc)
    if not lines:
        return []
    sizes = sorted(line["max_size"] for line in lines)
    median_size = sizes[len(sizes) // 2]

    regex_hits = [
        Chapter(line["text"], line["page"], line["page"], "heading-regex")
        for line in lines
        if chapter_re.search(line["text"])
    ]
    if len(regex_hits) >= 2:
        return regex_hits

    large_hits = [
        Chapter(line["text"], line["page"], line["page"], "heading-style")
        for line in lines
        if line["max_size"] >= median_size + 3 and line["y"] < 250 and len(line["text"]) <= 100
    ]
    return large_hits if len(large_hits) >= 2 else regex_hits


def detect_chapters(
    doc: Any,
    page_count: int,
    chapter_re: re.Pattern[str],
    ranges_json: Path | None,
) -> tuple[list[Chapter], str, list[str]]:
    warnings: list[str] = []
    if ranges_json:
        return chapters_from_ranges_json(ranges_json, page_count), "user-ranges", warnings

    outline_entries = select_outline_entries(doc.get_toc(simple=True), chapter_re)
    if outline_entries:
        return unique_chapters(outline_entries, page_count), "outline", warnings

    warnings.append("No usable PDF outline/bookmarks found; inferred chapters from headings.")
    heading_entries = chapters_from_headings(doc, chapter_re)
    if heading_entries:
        return unique_chapters(heading_entries, page_count), "heading", warnings

    warnings.append("No reliable heading boundaries found; exported the full document as one chapter.")
    return [Chapter("Full Document", 1, page_count, "fallback", ["No chapter boundaries detected."])], "fallback", warnings


def page_text_density_warnings(doc: Any, chapter: Chapter) -> list[str]:
    warnings: list[str] = []
    low_pages: list[int] = []
    for page_no in range(chapter.page_start, chapter.page_end + 1):
        page = doc[page_no - 1]
        text = clean_text(page.get_text("text", sort=True) or "")
        if len(text) < 40 and page.get_images(full=True):
            low_pages.append(page_no)
    if low_pages:
        warnings.append(
            "Low text density on image-heavy pages; OCR/enhanced pipeline may be needed: "
            + ", ".join(str(page) for page in low_pages[:20])
        )
    return warnings


def relativize_image_links(markdown: str, markdown_file: Path) -> str:
    def replace(match: re.Match[str]) -> str:
        alt, target = match.group(1), match.group(2).strip()
        if re.match(r"^[a-z]+://", target, re.I) or target.startswith("#"):
            return match.group(0)
        try:
            path = Path(target)
            if path.is_absolute() and path.exists():
                rel = link_relative(path, markdown_file)
                return f"![{alt}]({rel})"
            cwd_path = (Path.cwd() / path).resolve()
            if cwd_path.exists():
                rel = link_relative(cwd_path, markdown_file)
                return f"![{alt}]({rel})"
        except Exception:
            return match.group(0)
        return match.group(0)

    return LINK_RE.sub(replace, markdown)


def markdown_with_pymupdf4llm(
    pdf_path: Path,
    pages: range,
    images_dir: Path,
    markdown_file: Path,
    table_strategy: str,
) -> tuple[str, str, list[str]]:
    warnings: list[str] = []
    pymupdf4llm = import_pymupdf4llm()
    if pymupdf4llm is None:
        warnings.append("pymupdf4llm is not installed; used basic PyMuPDF text fallback.")
        return "", "pymupdf-basic", warnings

    try:
        text = pymupdf4llm.to_markdown(
            str(pdf_path),
            pages=list(pages),
            write_images=True,
            image_path=str(images_dir),
            image_format="png",
            embed_images=False,
            page_separators=True,
            table_strategy=table_strategy,
            show_progress=False,
        )
        return relativize_image_links(text, markdown_file), "pymupdf4llm", warnings
    except Exception as exc:
        warnings.append(f"pymupdf4llm extraction failed; used basic PyMuPDF text fallback: {exc}")
        return "", "pymupdf-basic", warnings


def basic_markdown(doc: Any, chapter: Chapter) -> str:
    parts: list[str] = []
    for page_no in range(chapter.page_start, chapter.page_end + 1):
        text = doc[page_no - 1].get_text("text", sort=True) or ""
        parts.append(f"\n\n<!-- page {page_no} -->\n\n{text.strip()}\n")
    return "\n".join(parts).strip() + "\n"


def extract_tables(doc: Any, chapter: Chapter, tables_dir: Path, chapter_index: int, output_root: Path) -> tuple[list[str], list[str]]:
    table_paths: list[str] = []
    warnings: list[str] = []
    for page_no in range(chapter.page_start, chapter.page_end + 1):
        page = doc[page_no - 1]
        try:
            finder = page.find_tables()
            tables = getattr(finder, "tables", finder) or []
        except Exception as exc:
            warnings.append(f"Table detection failed on page {page_no}: {exc}")
            continue

        for table_index, table in enumerate(tables, start=1):
            try:
                rows = table.extract()
                if not rows:
                    continue
                path = tables_dir / f"ch{chapter_index:03d}-p{page_no:04d}-table{table_index:02d}.csv"
                with path.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerows(rows)
                table_paths.append(output_relative(path, output_root))
            except Exception as exc:
                warnings.append(f"Table export failed on page {page_no}, table {table_index}: {exc}")
    return table_paths, warnings


def union_bbox(boxes: list[Any]) -> tuple[float, float, float, float]:
    return (
        min(float(box[0]) for box in boxes),
        min(float(box[1]) for box in boxes),
        max(float(box[2]) for box in boxes),
        max(float(box[3]) for box in boxes),
    )


def math_symbol_count(text: str) -> int:
    return sum(1 for char in text if char in MATH_COUNT_CHARS)


def is_formula_like_line(text: str) -> bool:
    if not text or len(text) > 180:
        return False
    if CAPTION_RE.search(text):
        return False
    if not MATH_HINT_RE.search(text):
        return False
    chinese_count = len(CHINESE_TEXT_RE.findall(text))
    if chinese_count > 24 and math_symbol_count(text) <= 2:
        return False
    return True


def is_independent_formula_line(text: str, bbox: Any, page_width: float) -> bool:
    if not is_formula_like_line(text):
        return False
    symbol_count = math_symbol_count(text)
    chinese_count = len(CHINESE_TEXT_RE.findall(text))
    alpha_word_count = len(re.findall(r"[A-Za-z]{2,}", text))
    if alpha_word_count > 6 and symbol_count <= 2:
        return False
    width = max(float(bbox[2]) - float(bbox[0]), 1)
    width_ratio = width / max(page_width, 1)
    center = (float(bbox[0]) + float(bbox[2])) / 2
    centered = abs(center - page_width / 2) <= page_width * 0.28
    numbered_equation = bool(re.search(r"\(?\d+(?:\.\d+)?\)?\s*$", text)) and symbol_count >= 1
    dense_math = symbol_count >= 3 and chinese_count <= 16
    compact_centered_math = symbol_count >= 1 and width_ratio <= 0.78 and centered and chinese_count <= 20
    return numbered_equation or dense_math or compact_centered_math


def line_formula_candidates(page: Any) -> list[tuple[str, Any]]:
    candidates: list[tuple[str, Any]] = []
    try:
        page_dict = page.get_text("dict", sort=True)
    except Exception:
        return candidates

    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = clean_text("".join(span.get("text", "") for span in spans))
            if not text or len(text) > 180 or not MATH_HINT_RE.search(text):
                continue
            bbox = line.get("bbox") or block.get("bbox")
            if bbox:
                candidates.append((text, bbox))
    return candidates


def block_formula_candidates(page: Any) -> list[tuple[str, Any]]:
    candidates: list[tuple[str, Any]] = []
    try:
        page_dict = page.get_text("dict", sort=True)
    except Exception:
        return candidates

    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        active_text: list[str] = []
        active_boxes: list[Any] = []
        last_y1: float | None = None

        def flush() -> None:
            nonlocal active_text, active_boxes, last_y1
            if active_text and active_boxes:
                candidates.append((" ".join(active_text), union_bbox(active_boxes)))
            active_text = []
            active_boxes = []
            last_y1 = None

        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = clean_text("".join(span.get("text", "") for span in spans))
            bbox = line.get("bbox") or block.get("bbox")
            if not bbox or not is_independent_formula_line(text, bbox, float(page.rect.width)):
                flush()
                continue
            y0 = float(bbox[1])
            if last_y1 is not None and y0 - last_y1 > 14:
                flush()
            active_text.append(text)
            active_boxes.append(bbox)
            last_y1 = float(bbox[3])
        flush()
    return candidates


def formula_candidates(page: Any, mode: str) -> list[tuple[str, Any]]:
    if mode == "line":
        return line_formula_candidates(page)
    if mode == "block":
        return block_formula_candidates(page)
    return []


def extract_formula_snapshots(
    fitz: Any,
    doc: Any,
    chapter: Chapter,
    formulas_dir: Path,
    chapter_index: int,
    output_root: Path,
    max_snapshots: int,
    mode: str,
) -> tuple[list[str], list[str]]:
    paths: list[str] = []
    warnings: list[str] = []
    if mode == "off" or max_snapshots <= 0:
        return paths, warnings
    limit_reached = False
    for page_no in range(chapter.page_start, chapter.page_end + 1):
        if len(paths) >= max_snapshots:
            limit_reached = True
            break
        page = doc[page_no - 1]
        for formula_index, (_text, bbox) in enumerate(formula_candidates(page, mode), start=1):
            if len(paths) >= max_snapshots:
                limit_reached = True
                break
            try:
                rect = fitz.Rect(bbox)
                rect.x0 = max(rect.x0 - 8, 0)
                rect.y0 = max(rect.y0 - 6, 0)
                rect.x1 = min(rect.x1 + 8, page.rect.width)
                rect.y1 = min(rect.y1 + 6, page.rect.height)
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=rect, alpha=False)
                path = formulas_dir / f"ch{chapter_index:03d}-p{page_no:04d}-formula{formula_index:02d}.png"
                pix.save(path)
                paths.append(output_relative(path, output_root))
            except Exception as exc:
                warnings.append(f"Formula snapshot failed on page {page_no}: {exc}")
    if limit_reached:
        warnings.append(
            f"Formula snapshot limit reached for chapter {chapter_index} "
            f"(mode={mode}, max={max_snapshots})."
        )
    return paths, warnings


def frontmatter(chapter: Chapter, index: int, source_pdf: Path, extraction_mode: str, warnings: list[str]) -> str:
    data = {
        "title": chapter.title,
        "source_pdf": str(source_pdf.resolve()),
        "chapter_index": index,
        "page_start": chapter.page_start,
        "page_end": chapter.page_end,
        "extraction_mode": extraction_mode,
        "warnings": warnings,
    }
    lines = ["---"]
    for key, value in data.items():
        if isinstance(value, list):
            if value:
                lines.append(f"{key}:")
                for item in value:
                    lines.append(f"  - {json.dumps(item, ensure_ascii=False)}")
            else:
                lines.append(f"{key}: []")
        elif isinstance(value, int):
            lines.append(f"{key}: {value}")
        else:
            lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def append_assets_section(
    markdown: str,
    tables: list[str],
    formulas: list[str],
    markdown_file: Path,
    output_root: Path,
) -> str:
    additions: list[str] = []
    if tables:
        additions.append("## Extracted Tables")
        additions.append("")
        for table in tables:
            rel = link_relative(output_root / table, markdown_file)
            additions.append(f"- [{Path(table).name}]({rel})")
    if formulas:
        if additions:
            additions.append("")
        additions.append("## Formula Snapshots")
        additions.append("")
        for formula in formulas:
            rel = link_relative(output_root / formula, markdown_file)
            additions.append(f"![{Path(formula).stem}]({rel})")
    if not additions:
        return markdown
    return markdown.rstrip() + "\n\n" + "\n".join(additions) + "\n"


def collect_new_images(images_dir: Path, before: set[Path], output_root: Path) -> list[str]:
    after = {path for path in images_dir.glob("**/*") if path.is_file()}
    return sorted(output_relative(path, output_root) for path in after - before)


def image_links_from_markdown(markdown: str, markdown_file: Path, output_root: Path) -> list[str]:
    paths: set[str] = set()
    for match in LINK_RE.finditer(markdown):
        target = match.group(2).strip().split("#", 1)[0]
        if not target or re.match(r"^[a-z]+://", target, re.I):
            continue
        candidate = (markdown_file.parent / target).resolve()
        try:
            if candidate.exists() and candidate.is_relative_to((output_root / "assets" / "images").resolve()):
                paths.add(output_relative(candidate, output_root))
        except Exception:
            continue
    return sorted(paths)


def write_warnings(output_root: Path, document_warnings: list[str], chapters: list[dict[str, Any]]) -> None:
    lines = ["# Extraction Warnings", ""]
    if document_warnings:
        lines.extend(f"- {warning}" for warning in document_warnings)
    else:
        lines.append("- No document-level warnings.")
    lines.append("")
    lines.append("## Chapter Warnings")
    for chapter in chapters:
        warnings = chapter.get("warnings") or []
        lines.append("")
        lines.append(f"### {chapter['index']:03d} {chapter['title']}")
        if warnings:
            lines.extend(f"- {warning}" for warning in warnings)
        else:
            lines.append("- No warnings.")
    (output_root / "extraction_warnings.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def split_pdf(args: argparse.Namespace) -> dict[str, Any]:
    fitz = require_pymupdf()
    pdf_path = args.pdf.resolve()
    doc = fitz.open(pdf_path)
    page_count = len(doc)
    if page_count == 0:
        raise ValueError("PDF has no pages.")

    chapter_re = re.compile(args.chapter_regex or DEFAULT_CHAPTER_PATTERN, re.IGNORECASE)
    output_root = (args.output / safe_filename(pdf_path.stem, "pdf")).resolve()
    chapters_dir = output_root / "chapters"
    images_dir = output_root / "assets" / "images"
    tables_dir = output_root / "assets" / "tables"
    formulas_dir = output_root / "assets" / "formulas"
    for directory in (chapters_dir, images_dir, tables_dir, formulas_dir):
        directory.mkdir(parents=True, exist_ok=True)

    ranges_json = args.ranges_json.resolve() if args.ranges_json else None
    chapters, detection_mode, document_warnings = detect_chapters(doc, page_count, chapter_re, ranges_json)

    manifest_chapters: list[dict[str, Any]] = []
    for index, chapter in enumerate(chapters, start=1):
        chapter_slug = safe_filename(chapter.title, f"chapter-{index}")
        markdown_file = chapters_dir / f"{index:03d}-{chapter_slug}.md"
        before_images = {path for path in images_dir.glob("**/*") if path.is_file()}

        extracted, extraction_mode, extraction_warnings = markdown_with_pymupdf4llm(
            pdf_path,
            range(chapter.page_start - 1, chapter.page_end),
            images_dir,
            markdown_file,
            args.table_strategy,
        )
        if not extracted:
            extracted = basic_markdown(doc, chapter)

        tables, table_warnings = extract_tables(doc, chapter, tables_dir, index, output_root)
        formulas, formula_warnings = extract_formula_snapshots(
            fitz,
            doc,
            chapter,
            formulas_dir,
            index,
            output_root,
            args.max_formula_snapshots,
            args.formula_snapshot_mode,
        )
        images = sorted(
            set(collect_new_images(images_dir, before_images, output_root))
            | set(image_links_from_markdown(extracted, markdown_file, output_root))
        )
        warnings = chapter.warnings + page_text_density_warnings(doc, chapter) + extraction_warnings + table_warnings + formula_warnings

        markdown = frontmatter(chapter, index, pdf_path, extraction_mode, warnings) + extracted.strip() + "\n"
        markdown = append_assets_section(markdown, tables, formulas, markdown_file, output_root)
        markdown_file.write_text(markdown, encoding="utf-8")

        manifest_chapters.append(
            {
                "index": index,
                "title": chapter.title,
                "page_start": chapter.page_start,
                "page_end": chapter.page_end,
                "markdown": output_relative(markdown_file, output_root),
                "images": images,
                "tables": tables,
                "formula_snapshots": formulas,
                "warnings": warnings,
            }
        )

    manifest = {
        "schema_version": "1.0",
        "source_pdf": str(pdf_path),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "tool": "split-pdf-chapters",
        "page_count": page_count,
        "chapter_detection": {"mode": detection_mode, "warnings": document_warnings},
        "chapters": manifest_chapters,
        "warnings": document_warnings,
    }
    (output_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_warnings(output_root, document_warnings, manifest_chapters)
    return manifest


def main() -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Split a PDF into chapter-level Markdown files.")
    parser.add_argument("pdf", type=Path, help="Input PDF path")
    parser.add_argument("--output", type=Path, default=Path("out"), help="Output base directory")
    parser.add_argument("--ranges-json", type=Path, help="Optional user-provided chapter ranges JSON")
    parser.add_argument("--chapter-regex", help="Optional chapter title regex used for heading inference")
    parser.add_argument("--table-strategy", default="lines_strict", help="PyMuPDF4LLM table strategy")
    parser.add_argument("--max-formula-snapshots", type=int, default=40, help="Maximum formula snapshots per chapter")
    parser.add_argument(
        "--formula-snapshot-mode",
        choices=("block", "line", "off"),
        default="block",
        help="Formula screenshot mode: block is precise default, line preserves legacy broad matching, off disables screenshots",
    )
    args = parser.parse_args()

    if not args.pdf.exists():
        print(f"PDF not found: {args.pdf}", file=sys.stderr)
        return 1

    try:
        manifest = split_pdf(args)
    except Exception as exc:
        print(f"Split failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps({"output": str((args.output / safe_filename(args.pdf.stem, "pdf")).resolve()), "chapters": len(manifest["chapters"])}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
