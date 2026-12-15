"""Turn the demo's Markdown documents into PDF files, next to them.

No extra package: a small converter for the Markdown these documents use (headings,
paragraphs, tables, code blocks, bold, inline code, links, images), then Microsoft Edge
(or Chrome) prints the page to PDF without opening a window.

    python demo/make_pdf.py                       (every .md of demo/openmdao)
    python demo/make_pdf.py demo/openmdao/walkthrough.md
"""
from __future__ import annotations

import html
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BROWSERS = [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")]

CSS = """
@page { size: A4; margin: 16mm 14mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; color: #191919; line-height: 1.45; }
h1 { font-size: 18pt; margin: 0 0 8pt; } h2 { font-size: 14pt; margin: 18pt 0 6pt; border-bottom: 1px solid #e7e7e7; }
h3 { font-size: 11.5pt; margin: 14pt 0 4pt; } p { margin: 4pt 0 6pt; }
code { font-family: Consolas, "Courier New", monospace; font-size: 8.5pt; background: #f3f3f3; padding: 0 2pt; }
pre { background: #f6f6f6; border: 1px solid #e7e7e7; padding: 6pt; font-size: 8pt; line-height: 1.3;
      white-space: pre-wrap; word-break: break-all; page-break-inside: auto; }
pre code { background: none; padding: 0; font-size: 8pt; }
pre .add { color: #006c10; } pre .del { color: #c22d2e; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0; table-layout: auto; }
th, td { border: 1px solid #d4d4d4; padding: 3pt 4pt; vertical-align: top; font-size: 8.5pt;
         overflow-wrap: anywhere; hyphens: none; }
th { background: #f3f3f3; text-align: left; } td code { background: none; font-size: 8pt; }
img { max-width: 100%; } a { color: #1b64be; text-decoration: none; }
.answer { border-left: 3px solid #d4d4d4; padding-left: 8pt; margin: 4pt 0 10pt; }
"""


def inline(text: str) -> str:
    """Bold, inline code, links and images inside one line of text."""
    whole = re.fullmatch(r"\*([^*].*?[^*])\*(\s.*)?", text)     # *a sentence with `code` in it*
    if whole:
        return f"<i>{inline(whole.group(1))}</i>{inline(whole.group(2) or '')}"
    parts = re.split(r"(`[^`]+`)", text)
    out = []
    for part in parts:
        if part.startswith("`") and part.endswith("`") and len(part) > 1:
            out.append(f"<code>{html.escape(part[1:-1])}</code>")
            continue
        t = html.escape(part, quote=False)
        t = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r'<img alt="\1" src="\2">', t)
        t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', t)
        t = re.sub(r"&lt;(https?://[^&\s]+)&gt;", r'<a href="\1">\1</a>', t)
        t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
        t = re.sub(r"(?<![\w*])\*([^*]+)\*(?![\w*])", r"<i>\1</i>", t)
        t = t.replace("&lt;br&gt;", "<br>")
        out.append(t)
    return "".join(out)


def table_row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
    return [inline(c.strip().replace("\\|", "|")) for c in cells]


def to_html(md: str, title: str) -> str:
    lines, out, i = md.split("\n"), [], 0
    para: list[str] = []

    def flush():
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        fence = re.match(r"^(`{3,})(\w*)\s*$", line)
        if fence:
            flush()
            ticks, lang, body = fence.group(1), fence.group(2), []
            i += 1
            while i < len(lines) and lines[i].rstrip() != ticks:
                body.append(lines[i])
                i += 1
            rows = [html.escape(b) for b in body]
            if lang == "diff":
                rows = [f'<span class="add">{r}</span>' if r.startswith("+") else
                        f'<span class="del">{r}</span>' if r.startswith("-") else r for r in rows]
            out.append("<pre><code>" + "\n".join(rows) + "</code></pre>")
        elif line.startswith("#"):
            flush()
            level = len(line) - len(line.lstrip("#"))
            out.append(f"<h{level}>{inline(line[level:].strip())}</h{level}>")
        elif line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s\-|:]+\|\s*$", lines[i + 1]):
            flush()
            head = table_row(line)
            i += 2
            body = []
            while i < len(lines) and lines[i].startswith("|"):
                body.append(table_row(lines[i]))
                i += 1
            out.append("<table><tr>" + "".join(f"<th>{c}</th>" for c in head) + "</tr>"
                       + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in body)
                       + "</table>")
            continue
        elif line.strip() == "<details><summary>answer</summary>":
            flush()
            out.append('<div class="answer">')
        elif line.strip() == "</details>":
            flush()
            out.append("</div>")
        elif line.startswith("- "):
            flush()
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(f"<li>{inline(lines[i][2:])}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue
        elif not line.strip():
            flush()
        else:
            para.append(line)
        i += 1
    flush()
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body>{''.join(out)}</body></html>")


def make_pdf(md_path: Path) -> Path:
    browser = next((b for b in BROWSERS if b.exists()), None)
    if browser is None:
        raise SystemExit("Edge or Chrome not found: cannot print to PDF.")
    page = md_path.with_suffix(".html")   # next to the .md, so relative image paths work
    page.write_text(to_html(md_path.read_text(encoding="utf-8"), md_path.stem), encoding="utf-8")
    pdf = md_path.with_suffix(".pdf")
    try:
        with tempfile.TemporaryDirectory() as profile:
            subprocess.run([str(browser), "--headless", "--disable-gpu", f"--user-data-dir={profile}",
                            "--no-pdf-header-footer", f"--print-to-pdf={pdf}", page.as_uri()],
                           check=True, capture_output=True, timeout=180)
    finally:
        page.unlink(missing_ok=True)
    return pdf


def main():
    paths = [Path(p) for p in sys.argv[1:]] or sorted((HERE / "openmdao").glob("*.md"))
    for p in paths:
        print(f"wrote {make_pdf(p.resolve())}")


if __name__ == "__main__":
    main()
