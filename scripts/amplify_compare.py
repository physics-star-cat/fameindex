#!/usr/bin/env python3
"""Compares how two hosts answer every URL shape of the site. Standard library only.

    python3 scripts/amplify_artifact.py
    python3 scripts/amplify_compare.py https://<branch>.<app>.amplifyapp.com [https://fameindex.net]

Requests each path from both hosts without following redirects and reports any difference in
status (301 and 308 count as the same), redirect path, content type, or the page itself
(title, canonical, robots meta, and a hash of the body). Paths: every page in
amplify-rules.json in its four shapes (/x, /x/, /x.html, /x/index.html), every sitemap URL,
the root files, the static files, the old /fame-index prefix and some unknown URLs.

Exit code 1 if anything differs beyond the known differences (KNOWN, below).
"""
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
LIVE = "https://fameindex.net"
# Unknown URLs end in 404 on both hosts but take a different route: Amplify 301s an unknown
# URL without a slash to the slashed form and then answers 404, where Vercel answers 404
# directly (and strips the slash or .html first). Rules cannot remove this.
KNOWN = {"/nope", "/nope/", "/nope.html", "/person", "/category", "/person/nobody"}
# Same meaning, different spelling.
TYPES = {"text/xml": "application/xml", "text/javascript": "application/javascript"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def fetch(base: str, path: str) -> dict:
    req = urllib.request.Request(base + path, headers={"User-Agent": "fameindex-host-compare/1.0"})
    try:
        resp = OPENER.open(req, timeout=30)
        status, headers, body = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        status, headers, body = e.code, e.headers, e.read()
    except Exception as e:  # network failure: report it as its own status
        return {"status": f"error: {e}"}
    out = {"status": "redirect" if status in (301, 308) else status}
    if out["status"] == "redirect":
        loc = urlsplit(headers.get("Location", ""))
        out["to"] = loc.path + (f"?{loc.query}" if loc.query else "")
        return out
    if status != 200:
        return out
    ctype = (headers.get("Content-Type") or "").split(";")[0].strip()
    out["type"] = TYPES.get(ctype, ctype)
    out["sha"] = hashlib.sha256(body).hexdigest()[:16]
    if out["type"] == "text/html":
        text = body.decode("utf-8", "replace")
        for key, pattern in (
            ("title", r"<title>(.*?)</title>"),
            ("canonical", r'<link rel="canonical" href="([^"]*)"'),
            ("robots", r'<meta name="robots" content="([^"]*)"'),
        ):
            m = re.search(pattern, text, re.S)
            out[key] = m.group(1).strip() if m else None
    return out


def paths() -> list:
    rules = json.loads((ROOT / "amplify-rules.json").read_text())
    pages = [r["source"] for r in rules if r["status"] == "200" and r["target"].endswith(".html")
             and r["source"] not in ("/", "/404.html")]
    found = {"/", "/index.html", "/fame-index", "/fame-index/about", "/fame-index/person/adele",
             "/nope", "/nope/", "/nope.html", "/person", "/category", "/person/nobody",
             "/static/missing.css"}
    for p in pages:
        found.update((p, f"{p}/", f"{p}.html", f"{p}/index.html"))
    sitemap = (ROOT / "site" / "output" / "sitemap.xml").read_text()
    found.update(urlsplit(u).path or "/" for u in re.findall(r"<loc>([^<]+)</loc>", sitemap))
    out = ROOT / "amplify-out"
    for f in out.rglob("*"):
        if f.is_file() and f.suffix != ".html":
            found.add("/" + f.relative_to(out).as_posix())
    return sorted(found)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    new = sys.argv[1].rstrip("/")
    old = (sys.argv[2] if len(sys.argv) > 2 else LIVE).rstrip("/")
    todo = paths()
    with ThreadPoolExecutor(8) as pool:
        a = list(pool.map(lambda p: fetch(old, p), todo))
        b = list(pool.map(lambda p: fetch(new, p), todo))
    diffs, known = [], []
    for p, x, y in zip(todo, a, b):
        if x != y:
            (known if p in KNOWN else diffs).append((p, x, y))
    print(f"{len(todo)} paths compared: {old} against {new}")
    print(f"{len(diffs)} differences, {len(known)} known differences")
    for p, x, y in diffs[:60]:
        print(f"  {p}\n    old: {x}\n    new: {y}")
    for p, x, y in known:
        print(f"  known: {p}  old {x.get('status')}  new {y.get('status')} {y.get('to', '')}")
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
