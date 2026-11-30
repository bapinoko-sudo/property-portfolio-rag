"""Download GOV.UK landlord guidance into data/docs/ as markdown.

Uses the public GOV.UK Content API. The text is Crown copyright, reused under the
Open Government Licence v3.0; data/SOURCES.md records every page and the retrieval date.
The snapshot is committed so that evals are reproducible; rerun this script to refresh it.
Run: python scripts/fetch_govuk.py
"""
import json
import re
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "data" / "docs"
PATHS = [
    "private-renting",
    "tenancy-deposit-protection",
    "deposit-protection-schemes-and-landlords",
    "renting-out-a-property",
    "private-renting-evictions",
    "evicting-tenants",
    "check-tenant-right-to-rent-documents",
    "guidance/domestic-private-rented-property-minimum-energy-efficiency-standard-landlord-guidance",
]


class _Text(HTMLParser):
    """Minimal HTML to markdown: headings, paragraphs and list items, separated by blank lines."""

    BLOCKS = {"p", "li", "h2", "h3", "h4", "td", "th"}

    def __init__(self):
        super().__init__()
        self.out, self.buf = [], []

    def _flush(self, prefix=""):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if text:
            self.out.append(prefix + text)

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCKS:
            self._flush()

    def handle_endtag(self, tag):
        if tag in self.BLOCKS:
            self._flush({"h2": "## ", "h3": "### ", "h4": "### ", "li": "- "}.get(tag, ""))

    def handle_data(self, data):
        self.buf.append(data)


def to_markdown(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    parser._flush()
    return "\n\n".join(parser.out)


def fetch(path: str) -> tuple[str, str]:
    with urllib.request.urlopen(f"https://www.gov.uk/api/content/{path}", timeout=30) as response:
        doc = json.load(response)
    details = doc.get("details", {})
    body = details.get("body") or ""
    if isinstance(body, list):  # some formats give [{content_type, content}]
        body = next((b["content"] for b in body if b.get("content_type") == "text/html"), "")
    sections = [to_markdown(body)] if body else []
    for part in details.get("parts") or []:
        sections.append(f"## {part['title']}\n\n{to_markdown(part.get('body', ''))}")
    return doc["title"].strip(), "\n\n".join(s for s in sections if s.strip())


def main() -> None:
    sources = [
        "# Sources",
        "",
        "The `govuk_*.md` files in `docs/` contain public sector information from GOV.UK, licensed under the",
        "[Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).",
        f"Retrieved {date.today().isoformat()} via the GOV.UK Content API and converted from HTML to markdown.",
        "They are a point-in-time snapshot for a retrieval demo, not current legal guidance.",
        "",
    ]
    for path in PATHS:
        try:
            title, text = fetch(path)
        except Exception as exc:  # a page that moved must not stop the rest of the snapshot
            print(f"SKIP {path}: {exc}")
            continue
        if len(text) < 500:
            print(f"SKIP {path}: only {len(text)} characters of text")
            continue
        name = "govuk_" + re.sub(r"[^a-z0-9]+", "_", path.rsplit("/", 1)[-1].lower()).strip("_")[:60] + ".md"
        (DOCS / name).write_text(f"# {title} (GOV.UK)\n\n{text}\n", encoding="utf-8", newline="\n")
        sources.append(f"- `{name}`: [{title}](https://www.gov.uk/{path})")
        print(f"ok   {name}: {len(text):,} characters")
    (DOCS.parent / "SOURCES.md").write_text("\n".join(sources) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
