# Split PDF Chapters Output Contract

## Directory Layout

Given `python scripts/split_pdf_chapters.py book.pdf --output out`, write:

```text
out/
  book/
    chapters/
      001-front-matter.md
      002-chapter-1.md
    assets/
      images/
      tables/
      formulas/
    manifest.json
    extraction_warnings.md
```

All Markdown links to local assets must be relative to the chapter Markdown file.

## Chapter Markdown

Each chapter file starts with YAML frontmatter:

```yaml
---
title: "Chapter title"
source_pdf: "C:/absolute/path/book.pdf"
chapter_index: 1
page_start: 1
page_end: 12
extraction_mode: "pymupdf4llm"
warnings:
  - "Optional warning"
---
```

After frontmatter, include the extracted chapter Markdown. If table CSVs or formula snapshots are created, append short sections linking to those assets.

Formula snapshots are optional visual aids. The default splitter mode is `--formula-snapshot-mode block`, which targets independent formula-like blocks and avoids most inline prose/code matches. `--formula-snapshot-mode line` preserves the older broad behavior; `off` disables snapshots while leaving extractable formula text in Markdown.

## Manifest Schema

`manifest.json` is UTF-8 JSON with:

- `schema_version`: string, currently `"1.0"`.
- `source_pdf`: absolute source PDF path.
- `created_at`: UTC ISO timestamp.
- `tool`: `"split-pdf-chapters"`.
- `page_count`: integer PDF page count.
- `chapter_detection`: object with `mode` and `warnings`.
- `chapters`: ordered list of chapter records.
- `warnings`: document-level warnings.

Each chapter record includes:

- `index`: 1-based integer.
- `title`: chapter title.
- `page_start`, `page_end`: 1-based inclusive page range.
- `markdown`: relative path from output root.
- `images`, `tables`, `formula_snapshots`: relative asset paths from output root.
- `warnings`: chapter-specific warnings.

## V1 Degradation Policy

- If text density is very low, emit warnings and keep any extractable text instead of pretending OCR succeeded.
- If table extraction fails, preserve surrounding extracted text and record the failure.
- If formula-like text cannot be cropped, keep the text and warning only.
- If formula snapshot limits are reached, keep all extracted text and record a warning that includes the mode and max count.
- If no outline or heading boundary is found, write one full-document chapter.
- Do not call cloud OCR, LLM APIs, or Docling automatically in v1.
