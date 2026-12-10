#!/usr/bin/env python3
"""The download button points to the codecrafters.dk mirror once it has the current release's ISO, and it is the
very same file: its SHA-256 matches the one on the download page. Until then (and whenever the mirror does not answer)
the button points to SourceForge, as tools/release-finish.py in the OS repository leaves it at a release.

The release goes: the ISO onto SourceForge -> codecrafters.dk sees it, downloads it and hosts it -> this check
(.github/workflows/mirror.yml: scheduled every 15 minutes, and a run keeps trying for up to 3 hours) sees it there,
downloads it once to check the SHA-256 -> the button points there, with SourceForge next to it.

docs/mirror.json keeps what was checked (file, ETag, size), so the 5 GB download happens once per file, not every
run. A file that did not match is kept there too, and checked again only when it changes. Prints changed=true to
$GITHUB_OUTPUT when download.html changed.
"""
import datetime
import email.utils
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"
PAGE = DOCS / "download.html"
STATE = DOCS / "mirror.json"
MIRROR = "https://codecrafters.dk/download/sloth-os/"
SF = "https://sourceforge.net/projects/sloth-os/files"
AGENT = {"User-Agent": "sloth-os-website-mirror-check"}
# the button as release-finish.py writes it, with the mirror's extra links after it (if any)
BUTTON = re.compile(r'<a class="button button-primary" href="[^"]+">Download Sloth OS ([0-9.]+) \(([^)]+)\) ↗</a> '
                    r'(<a href="[^"]+">Torrent</a> · <a href="[^"]+">SHA-256 checksum</a>)'
                    r'(?:<span class="mirror-alt">.*?</span>)?')
FRESH = datetime.timedelta(minutes=10)   # a file changed this recently may still be being copied onto the mirror
RETRY = 300                              # seconds between tries while MIRROR_WAIT lasts


def head(url):
    req = urllib.request.Request(url, method="HEAD", headers=AGENT)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.headers


def sha256(url):
    h, size = hashlib.sha256(), 0
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=120) as r:
        while chunk := r.read(4 << 20):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def button(version, size, rest, mirror):
    sf = f"{SF}/{version}/sloth-os-{version}-x86_64.iso/download"
    if not mirror:
        return f'<a class="button button-primary" href="{sf}">Download Sloth OS {version} ({size}) ↗</a> {rest}'
    return (f'<a class="button button-primary" href="{mirror}">Download Sloth OS {version} ({size}) ↗</a> {rest}'
            f'<span class="mirror-alt"> · <a href="{sf}">From SourceForge</a><br><small>The download is hosted by '
            f'<a href="https://codecrafters.dk/">codecrafters.dk</a>, thank you!</small></span>')


def check(name, sha):
    """The mirror's URL when it serves the same file, else None (and why, for the log)."""
    url = MIRROR + name
    try:
        h = head(url)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, f"the mirror does not have {name} ({e})"
    seen = {"file": name, "sha256": sha, "etag": h.get("ETag"), "bytes": int(h.get("Content-Length") or 0)}
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if {k: state.get(k) for k in seen} == seen:
        if state.get("ok"):
            return url, "checked before, unchanged"
        return None, "this file did not match before, and it has not changed"
    modified = h.get("Last-Modified")
    if modified and datetime.datetime.now(datetime.UTC) - email.utils.parsedate_to_datetime(modified) < FRESH:
        return None, f"{name} changed in the last minutes, maybe still being copied: checked next time"
    print(f"Downloading {url} ({seen['bytes'] / 1e9:.1f} GB) to check its SHA-256…", flush=True)
    try:
        got, size = sha256(url)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, f"the download stopped ({e})"
    ok = got == sha
    STATE.write_text(json.dumps({**seen, "ok": ok, "got": got, "checked": datetime.date.today().isoformat()},
                                indent=1) + "\n")
    if not ok:
        print(f"::warning::The mirror's {name} is not the released file: SHA-256 {got}, {size} bytes, expected "
              f"{sha}. The button stays on SourceForge.")
        return None, "SHA-256 mismatch"
    return url, "downloaded, the SHA-256 matches"


def main():
    page = PAGE.read_text(encoding="utf-8")
    m = BUTTON.search(page)
    sha = re.search(r"<code>([0-9a-f]{64})</code>", page)
    if not m or not sha:
        sys.exit("ERROR: download.html: the download button or the checksum has changed")
    version, size, rest = m.groups()
    # GitHub starts the "every 15 minutes" schedule only every 10-14 hours (seen 2026-12-07..10), so one run waits
    # here, trying again every few minutes: for a new release until the mirror has it, and for a mirror that did not
    # answer once (a timeout on 2026-12-09 sent the button to SourceForge for 13 hours) before giving up on it
    deadline = time.monotonic() + float(os.environ.get("MIRROR_WAIT", "0"))
    while True:
        mirror, why = check(f"sloth-os-{version}-x86_64.iso", sha.group(1))
        if mirror or time.monotonic() + RETRY > deadline:
            break
        print(f"Not yet ({why}): trying again in {RETRY // 60} minutes", flush=True)
        time.sleep(RETRY)
    print(f"Sloth OS {version}: {'codecrafters.dk' if mirror else 'SourceForge'} ({why})")
    new = page[:m.start()] + button(version, size, rest, mirror) + page[m.end():]
    if new != page:
        PAGE.write_text(new, encoding="utf-8")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print(f"changed={'true' if new != page else 'false'}", file=out)
            print(f"host={'codecrafters.dk' if mirror else 'SourceForge'}", file=out)


if __name__ == "__main__":
    main()
