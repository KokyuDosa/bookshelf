"""The deploy gives the website's scripts versioned addresses (src/bookshelf/stamp.py)."""

import re
import shutil

import pytest

from bookshelf.paths import PROJECT_ROOT
from bookshelf.stamp import stamp


@pytest.fixture
def site(tmp_path):
    copy = tmp_path / "site"
    for name in ("index.html", "app.js", "search.js"):
        copy.mkdir(exist_ok=True)
        shutil.copy(PROJECT_ROOT / "site" / name, copy / name)
    return copy


def test_scripts_get_versioned_addresses(site):
    versions = stamp(site)
    app = (site / "app.js").read_text("utf-8")
    html = (site / "index.html").read_text("utf-8")
    assert f'from "./search.js?v={versions["search.js"]}"' in app
    assert f'<script type="module" src="app.js?v={versions["app.js"]}">' in html
    assert re.fullmatch(r"[0-9a-f]{10}", versions["app.js"])


def test_a_new_search_js_changes_both_addresses(site, tmp_path):
    first = stamp(site)
    again = tmp_path / "again"
    shutil.copytree(PROJECT_ROOT / "site", again, ignore=shutil.ignore_patterns("data"))
    with open(again / "search.js", "a", encoding="utf-8") as f:
        f.write("\n// changed\n")
    second = stamp(again)
    assert first["search.js"] != second["search.js"]
    assert first["app.js"] != second["app.js"]


def test_refuses_a_file_it_doesnt_recognise(site):
    (site / "index.html").write_text("<script src='other.js'></script>", encoding="utf-8")
    with pytest.raises(ValueError, match=r"index\.html"):
        stamp(site)


def test_the_workflow_stamps_before_uploading():
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "pages.yml").read_text("utf-8")
    assert workflow.index("python3 src/bookshelf/stamp.py site") < workflow.index(
        "upload-pages-artifact"
    )
