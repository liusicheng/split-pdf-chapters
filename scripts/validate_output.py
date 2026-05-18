#!/usr/bin/env python
"""Validate split-pdf-chapters output."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
REQUIRED_FRONTMATTER = {
    "title",
    "source_pdf",
    "chapter_index",
    "page_start",
    "page_end",
    "extraction_mode",
    "warnings",
}


def is_external(target: str) -> bool:
    if bool(re.match(r"^[a-z]+://", target, re.I)) or target.startswith("#") or target.startswith("mailto:"):
        return True
    host = re.split(r"[\\/×?]", target.strip(), maxsplit=1)[0].lower()
    local_exts = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".csv", ".tsv", ".md", ".txt", ".pdf")
    return ("." in host or host.startswith("www.")) and not host.endswith(local_exts)


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def parse_frontmatter(markdown: str) -> set[str]:
    if not markdown.startswith("---\n"):
        return set()
    end = markdown.find("\n---", 4)
    if end == -1:
        return set()
    keys: set[str] = set()
    for line in markdown[4:end].splitlines():
        if ":" in line and not line.startswith(" "):
            keys.add(line.split(":", 1)[0].strip())
    return keys


def validate_page_coverage(manifest: dict[str, Any], errors: list[str]) -> None:
    page_count = int(manifest.get("page_count") or 0)
    covered: list[int] = []
    for chapter in manifest.get("chapters", []):
        start = int(chapter.get("page_start") or 0)
        end = int(chapter.get("page_end") or 0)
        if start < 1 or end < start or end > page_count:
            errors.append(f"Invalid page range in chapter {chapter.get('index')}: {start}-{end}")
        covered.extend(range(start, end + 1))
    expected = list(range(1, page_count + 1))
    if sorted(covered) != expected:
        errors.append("Chapter page ranges do not cover every page exactly once.")


def validate_links(markdown_path: Path, errors: list[str]) -> None:
    text = markdown_path.read_text(encoding="utf-8-sig")
    keys = parse_frontmatter(text)
    missing = REQUIRED_FRONTMATTER - keys
    if missing:
        errors.append(f"{markdown_path.name} missing frontmatter keys: {', '.join(sorted(missing))}")

    for target in LINK_RE.findall(text):
        target = target.strip()
        if is_external(target):
            continue
        target = target.split("#", 1)[0]
        if not target:
            continue
        candidate = (markdown_path.parent / target).resolve()
        if not candidate.exists():
            errors.append(f"Broken local link in {markdown_path.name}: {target}")


def validate_manifest_assets(output_root: Path, manifest: dict[str, Any], errors: list[str]) -> None:
    for chapter in manifest.get("chapters", []):
        markdown = chapter.get("markdown")
        if not markdown:
            errors.append(f"Chapter {chapter.get('index')} has no markdown path.")
            continue
        markdown_path = output_root / markdown
        if not markdown_path.exists():
            errors.append(f"Markdown file missing: {markdown}")
            continue
        validate_links(markdown_path, errors)

        for field in ("images", "tables", "formula_snapshots"):
            for asset in chapter.get(field, []):
                if not (output_root / asset).exists():
                    errors.append(f"Manifest references missing {field} asset: {asset}")


def validate(output_root: Path) -> tuple[list[str], list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    manifest_path = output_root / "manifest.json"
    if not manifest_path.exists():
        return [f"manifest.json not found under {output_root}"], warnings, {}

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return [f"Could not read manifest.json: {exc}"], warnings, {}

    if manifest.get("schema_version") != "1.0":
        errors.append("Unsupported or missing manifest schema_version.")
    if manifest.get("tool") != "split-pdf-chapters":
        errors.append("Manifest tool must be split-pdf-chapters.")
    if not manifest.get("chapters"):
        errors.append("Manifest contains no chapters.")
    if not (output_root / "extraction_warnings.md").exists():
        warnings.append("extraction_warnings.md is missing.")

    validate_page_coverage(manifest, errors)
    validate_manifest_assets(output_root, manifest, errors)
    return errors, warnings, manifest


def main() -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Validate split-pdf-chapters output folder.")
    parser.add_argument("output_root", type=Path, help="Output root containing manifest.json")
    args = parser.parse_args()

    errors, warnings, manifest = validate(args.output_root.resolve())
    result = {
        "output_root": str(args.output_root.resolve()),
        "chapters": len(manifest.get("chapters", [])) if manifest else 0,
        "errors": errors,
        "warnings": warnings,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
