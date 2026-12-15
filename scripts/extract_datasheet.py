#!/usr/bin/env python3
"""Extract structured datasheet sections, pinouts, and ratings with PDF page anchors.

Requires PyMuPDF (`fitz`). Anchors every extracted snippet to `<filename>#p<1-based-page>`
so hardware SSOT specs and schematics never rely on unverified memory.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError as exc:
    sys.stderr.write(f"ERROR: PyMuPDF (fitz) is required: {exc}\n")
    sys.exit(2)

DEFAULT_KEYWORDS = [
    "pin configuration",
    "pin functions",
    "pin descriptions",
    "pinout",
    "absolute maximum ratings",
    "recommended operating conditions",
    "thermal information",
    "electrical characteristics",
    "strapping",
    "boot mode",
    "feedback",
    "typical application",
    "package outline",
    "land pattern",
]


def parse_page_spec(spec: str, page_count: int) -> list[int]:
    pages: set[int] = set()
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start_s, end_s = token.split("-", 1)
            start = max(1, int(start_s))
            end = min(page_count, int(end_s))
            pages.update(range(start, end + 1))
        else:
            p = int(token)
            if 1 <= p <= page_count:
                pages.add(p)
    return sorted(pages)


def extract_datasheet(
    pdf_path: Path,
    keywords: list[str],
    explicit_pages: str | None = None,
    max_hits_per_kw: int = 4,
    extract_tables: bool = True,
) -> dict:
    doc = fitz.open(pdf_path)
    toc = [
        {"level": lvl, "title": title.strip(), "page": page}
        for lvl, title, page in doc.get_toc(simple=True)
    ]

    kw_patterns = [(kw, re.compile(re.escape(kw), re.IGNORECASE)) for kw in keywords]
    keyword_hits: dict[str, list[int]] = {kw: [] for kw in keywords}
    selected_pages: set[int] = set()

    if explicit_pages:
        selected_pages.update(parse_page_spec(explicit_pages, doc.page_count))
    else:
        # Always include page 1 (title/features summary)
        if doc.page_count >= 1:
            selected_pages.add(1)
        for pno in range(doc.page_count):
            text = doc[pno].get_text("text")
            for kw, pat in kw_patterns:
                if pat.search(text):
                    if len(keyword_hits[kw]) < max_hits_per_kw:
                        keyword_hits[kw].append(pno + 1)
                        selected_pages.add(pno + 1)

    extracted_pages: list[dict] = []
    for p1 in sorted(selected_pages):
        page = doc[p1 - 1]
        text = page.get_text("text").strip()
        tables_data: list[list[list[str]]] = []
        if extract_tables and hasattr(page, "find_tables"):
            try:
                tf = page.find_tables()
                for tbl in tf.tables[:6]:
                    rows = tbl.extract()
                    cleaned = [
                        [(cell or "").replace("\n", " ").strip() for cell in row]
                        for row in rows
                    ]
                    if cleaned:
                        tables_data.append(cleaned)
            except Exception:
                pass
        extracted_pages.append(
            {
                "page": p1,
                "anchor": f"{pdf_path.name}#p{p1}",
                "text": text,
                "tables": tables_data,
            }
        )

    result = {
        "file": str(pdf_path),
        "filename": pdf_path.name,
        "page_count": doc.page_count,
        "toc": toc,
        "keyword_hits": {k: v for k, v in keyword_hits.items() if v},
        "extracted_page_numbers": sorted(selected_pages),
        "pages": extracted_pages,
    }
    doc.close()
    return result


def render_markdown(data: dict) -> str:
    lines: list[str] = [
        f"# Datasheet Extract: `{data['filename']}`",
        "",
        f"- **Total Pages**: {data['page_count']}",
        f"- **Extracted Pages**: {', '.join(str(p) for p in data['extracted_page_numbers'])}",
        "",
    ]
    if data["keyword_hits"]:
        lines.append("## Keyword Page Index")
        for kw, pages in data["keyword_hits"].items():
            anchors = ", ".join(f"`{data['filename']}#p{p}`" for p in pages)
            lines.append(f"- **{kw}**: {anchors}")
        lines.append("")

    if data["toc"]:
        lines.append("## Table of Contents (First 40 entries)")
        for entry in data["toc"][:40]:
            indent = "  " * max(0, entry["level"] - 1)
            lines.append(f"{indent}- {entry['title']} (`{data['filename']}#p{entry['page']}`)")
        lines.append("")

    lines.append("## Extracted Pages")
    for p in data["pages"]:
        lines.append(f"### Page {p['page']} (`{p['anchor']}`)")
        if p["tables"]:
            lines.append(f"Detected {len(p['tables'])} table(s):")
            for idx, tbl in enumerate(p["tables"], start=1):
                lines.append(f"\n**Table {idx}**")
                if not tbl:
                    continue
                header = tbl[0]
                lines.append("| " + " | ".join(header) + " |")
                lines.append("| " + " | ".join(["---"] * len(header)) + " |")
                for row in tbl[1:40]:
                    padded = row + [""] * max(0, len(header) - len(row))
                    lines.append("| " + " | ".join(padded[: len(header)]) + " |")
        lines.append("\n```text")
        lines.append(p["text"][:6000])
        lines.append("```\n")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract anchored datasheet specs/pinouts from PDF")
    parser.add_argument("pdf", type=Path, help="Path to vendor datasheet PDF")
    parser.add_argument("--pages", type=str, default=None, help="Explicit 1-based page list, e.g. '1,4-6,12'")
    parser.add_argument("--keywords", type=str, default=None, help="Comma-separated custom search keywords")
    parser.add_argument("--out-dir", type=Path, default=None, help="Write <stem>.md and <stem>.json into this folder")
    parser.add_argument("--no-tables", action="store_true", help="Skip table detection for faster extraction")
    parser.add_argument("--json-stdout", action="store_true", help="Emit JSON summary to stdout")
    args = parser.parse_args()

    if not args.pdf.exists():
        sys.stderr.write(f"ERROR: File not found: {args.pdf}\n")
        return 1

    kws = (
        [k.strip() for k in args.keywords.split(",") if k.strip()]
        if args.keywords
        else DEFAULT_KEYWORDS
    )
    data = extract_datasheet(
        args.pdf,
        keywords=kws,
        explicit_pages=args.pages,
        extract_tables=not args.no_tables,
    )

    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        md_path = args.out_dir / f"{args.pdf.stem}.extract.md"
        json_path = args.out_dir / f"{args.pdf.stem}.extract.json"
        md_path.write_text(render_markdown(data), encoding="utf-8")
        json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        summary = {
            "status": "ok",
            "pdf": str(args.pdf),
            "page_count": data["page_count"],
            "extracted_pages": data["extracted_page_numbers"],
            "markdown_out": str(md_path),
            "json_out": str(json_path),
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    elif args.json_stdout:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(render_markdown(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
