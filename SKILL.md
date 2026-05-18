---
name: split-pdf-chapters
description: Split copyable-text PDFs, textbooks, lecture notes, papers, manuals, or Chinese-language teaching materials into chapter-level Markdown while preserving image links, extracted table CSVs, formula clues, page ranges, and extraction warnings. Use when Codex needs to inspect a PDF, infer chapter boundaries from outlines/bookmarks or heading text, and produce a structured Markdown folder for downstream reading, RAG, courseware, or note-taking workflows.
---

# Split PDF Chapters

## Overview

Use this skill to convert a primarily text-based PDF into one Markdown file per chapter. The v1 workflow is local-first and optimized for PDFs whose text can be selected or copied.

For scanned PDFs, copy-protected PDFs with scrambled text, or books with unusually complex layouts, run the probe first and report that OCR or a heavier Docling-style pipeline may be needed.

## Workflow

1. Probe the PDF before splitting:

```bash
python scripts/probe_pdf.py input.pdf
```

Use the probe output to confirm page count, outline/bookmark availability, text density, suspected scanned pages, image counts, and table candidates.

2. Split the PDF:

```bash
python scripts/split_pdf_chapters.py input.pdf --output out
```

The splitter writes `out/<pdf-stem>/chapters/*.md`, `assets/images/`, `assets/tables/`, `assets/formulas/`, `manifest.json`, and `extraction_warnings.md`.

For large textbooks with many formulas or code-like expressions, keep the default formula mode:

```bash
python scripts/split_pdf_chapters.py input.pdf --output out --formula-snapshot-mode block
```

Use `--formula-snapshot-mode line` only when you need the older broad behavior that snapshots any formula-like line. Use `--formula-snapshot-mode off` when Markdown text is enough and speed matters most.

3. Validate the result:

```bash
python scripts/validate_output.py out/<pdf-stem>
```

Fix missing assets, broken links, suspicious page ranges, or empty chapters before presenting the output as complete.

## Chapter Boundaries

Use this precedence:

1. User-provided ranges via `--ranges-json`.
2. PDF outline/bookmarks from `doc.get_toc()`.
3. Heading inference from large/bold text and default chapter patterns such as `Chapter 1`, `Chap. 2`, Chinese chapter markers, `1 Title`, and `1.1 Title`.
4. One full-document Markdown file if no reliable chapter boundary is found.

When outline entries include many nested sections, the splitter chooses chapter-like titles first, then the shallowest outline level with multiple entries.

## Content Handling

- Images: use PyMuPDF4LLM image writing and keep Markdown links relative to each chapter file.
- Tables: keep PyMuPDF4LLM Markdown output and additionally export detected tables as CSV under `assets/tables/`.
- Formulas: preserve extractable text. By default, snapshot only independent formula-like blocks (`--formula-snapshot-mode block`) to avoid capturing ordinary prose or code. The legacy broad line matcher remains available with `--formula-snapshot-mode line`; do not promise LaTeX reconstruction in v1.
- Warnings: record low text density pages, failed table extraction, missing outlines, formula snapshot limits, and fallback extraction modes.

## Robustness Notes

- `--ranges-json` accepts UTF-8 files with or without a BOM.
- Keep image links relative to each chapter Markdown file; run `validate_output.py` after every split.
- If formula snapshot limits are reached repeatedly, prefer `block` mode, lower `--max-formula-snapshots`, or disable snapshots instead of letting long books stall.

## Dependencies

Install the v1 dependencies if the scripts report missing modules:

```bash
python -m pip install pymupdf pymupdf4llm
```

Optional packages such as `pandas` or `tabulate` are not required by these scripts. Do not add Docling as a required dependency for v1; treat it as a future enhanced pipeline for scanned or layout-heavy documents.

## Output Contract

Read `references/output_contract.md` when changing output paths, manifest fields, Markdown frontmatter, or validation behavior.
