#!/usr/bin/env python3
"""Builds the AWS Amplify artefact from site/output. Standard library only.

Vercel served site/output with cleanUrls: /about answered from about/index.html. Amplify
301s /x to /x/ when a page is stored as x/index.html, and its wildcard rules cannot safely
rewrite /<*> to /<*>.html (unknown URLs then redirect for ever). So every page becomes a flat
x.html file with its own four rules:
    /x/, /x.html and /x/index.html 301 to /x, and /x serves x.html.
Anything without a rule is a true 404.

Output, both at the repo root and both gitignored:
    amplify-out/         the site as Amplify stores it
    amplify-rules.json   Amplify custom rules

A page without a rule returns 404, so the rules must be applied with every deploy that adds
pages. amplify.yml does that on each build.
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "site" / "output"
OUT = ROOT / "amplify-out"
RULES = ROOT / "amplify-rules.json"
NOT_FOUND = ROOT / "site" / "amplify" / "404.html"
HOST = "fameindex.net"


def rule(source: str, target: str, status: str) -> dict:
    return {"source": source, "target": target, "status": status}


def main() -> int:
    if not (SRC / "index.html").is_file():
        print(f"amplify_artifact: {SRC}/index.html missing; build the site first", file=sys.stderr)
        return 1

    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(SRC, OUT, ignore=shutil.ignore_patterns(".gitkeep", ".DS_Store"))
    shutil.copyfile(NOT_FOUND, OUT / "404.html")

    pages = []
    for file in sorted(OUT.rglob("index.html")):
        if file.parent == OUT:
            continue
        route = file.parent.relative_to(OUT).as_posix()
        file.rename(OUT / f"{route}.html")
        try:
            file.parent.rmdir()
        except OSError:
            pass  # still holds child pages, e.g. blog/2026-M11.html beside blog.html
        pages.append(f"/{route}")
    pages.sort()

    rules = [
        rule(f"https://www.{HOST}", f"https://{HOST}", "301"),
        rule(f"https://www.{HOST}/<*>", f"https://{HOST}/<*>", "301"),
    ]
    for item in sorted(OUT.iterdir()):
        if item.is_file() and item.suffix != ".html":
            rules.append(rule(f"/{item.name}", f"/{item.name}", "200"))
    rules.append(rule("/404.html", "/404.html", "200"))
    rules.append(rule("/static/<*>", "/static/<*>", "200"))
    rules += [rule("/index.html", "/", "301"), rule("/", "/index.html", "200")]
    # From vercel.json: the site once lived under /fame-index.
    rules += [rule("/fame-index", "/", "301"), rule("/fame-index/<*>", "/<*>", "301")]
    for p in pages:
        rules += [
            rule(f"{p}/", p, "301"),
            rule(f"{p}.html", p, "301"),
            rule(f"{p}/index.html", p, "301"),
            rule(p, f"{p}.html", "200"),
        ]
    rules.append(rule("/<*>", "/404.html", "404-200"))

    RULES.write_text(json.dumps(rules))
    print(f"amplify_artifact: {len(pages)} flat pages, {len(rules)} rules")
    return 0


if __name__ == "__main__":
    sys.exit(main())
