"""Give the website's scripts addresses that change with their content: app.js?v=1a2b3c4d5e.

Browsers keep GitHub Pages files for up to 10 minutes. Without this, a visit soon after a deploy
can run the new app.js with an old saved search.js, which stops the page at "Loading". With
it, a page only ever asks for the scripts that were deployed with it.

The deploy workflow runs it on its copy of site/ just before uploading:
    python3 src/bookshelf/stamp.py site
Standard library only, so it runs without installing bookshelf. Your own site/ files are never
changed.
"""

import hashlib
import re
import sys
from pathlib import Path


def _version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def _replace_once(path: Path, pattern: str, replacement: str) -> None:
    text = path.read_text(encoding="utf-8")
    new, count = re.subn(pattern, replacement, text)
    if count != 1:
        raise ValueError(f"{path.name}: expected {pattern!r} once, found it {count} times")
    path.write_text(new, encoding="utf-8", newline="")


def stamp(site: Path) -> dict[str, str]:
    """Rewrite site/app.js and site/index.html in place. Returns the versions given."""
    search_v = _version(site / "search.js")
    _replace_once(site / "app.js", r'from "\./search\.js"', f'from "./search.js?v={search_v}"')
    app_v = _version(site / "app.js")  # after the change: a new search.js makes a new app.js too
    _replace_once(site / "index.html", r'src="app\.js"', f'src="app.js?v={app_v}"')
    return {"search.js": search_v, "app.js": app_v}


if __name__ == "__main__":
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    for name, version in stamp(folder).items():
        print(f"{name}?v={version}")
