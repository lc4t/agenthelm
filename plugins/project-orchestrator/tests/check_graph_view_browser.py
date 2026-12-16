"""Opt-in offline regression. Run this file with --chrome /absolute/path/to/chrome and local Playwright."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import tempfile
from unittest import mock

from test_assets import assets, case_record, write
import graph_view


def check(page, url, lang):
    requests, errors = [], []
    page.on("request", lambda request: requests.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: (errors.append(dialog.message), dialog.dismiss()))
    page.goto(url)
    page.set_default_timeout(5000)
    zh = lang == "zh"

    def counts(total, matched, drawn):
        assert page.locator("#stats strong").first.inner_text() == str(total)
        assert page.locator("#matches").inner_text() == ("符合筛选 " if zh else "Matched ") + str(matched)
        assert page.locator("#listCount").inner_text() == ("图中显示 " if zh else "On canvas ") + str(drawn)
        assert page.locator("#results button").count() == drawn

    counts(7, 7, 4)
    page.locator("#results button", has_text="Studio").click()
    counts(7, 7, 6)
    details = page.locator("#details")
    assert ("包含 · 自动识别 · 目录结构" if zh else "Contains · Auto-detected · Folder structure") in details.inner_text()
    page.fill("#search", "mem:MEM-1")
    counts(7, 1, 1)
    assert page.locator("#results small").inner_text() == "0"
    assert page.locator("#degrees span").all_inner_texts() == (
        ["图中邻居 0", "全部邻居 2"] if zh else ["Neighbors on canvas 0", "All neighbors 2"])
    assert ("依据来自" if zh else "Supported by") in details.inner_text()
    assert "builtin:" not in details.inner_text() and "supported_by" not in details.inner_text()
    page.fill("#search", "doc:cases/A/docs/notes.md")
    assert page.locator("#degrees span").last.inner_text().endswith(" 2")
    page.check("#hide")
    counts(5, 1, 1)
    assert page.locator("#degrees span").last.inner_text().endswith(" 1")
    assert page.locator("#total-document").inner_text() == "2"
    assert not page.locator("#details div.link").count()
    assert "Sealed" not in page.content()
    assert "</script>" in details.inner_text() and not page.locator("img").count()
    page.set_viewport_size({"width": 360, "height": 740})
    page.click("[data-tab=filters]")
    page.fill("#search", "")
    page.fill("#search", "mem:MEM-1")
    assert page.locator("#results button").bounding_box()["y"] < 700
    page.click("#results button")
    page.wait_for_function("selected.node_id === 'mem:MEM-1' && Math.abs(selected.px-width/2) < 1")
    assert requests == [url] and not errors, (requests, errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, required=True)
    chrome = parser.parse_args().chrome
    if not chrome.is_absolute() or not chrome.is_file():
        parser.error("Supply an absolute path to a local browser executable.")
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {
            "HOME": tmp, "TMPDIR": tmp, "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}, clear=True):
        root = Path(tmp).resolve() / "studio"
        case_record(root, "A", "Studio", files={
            "docs/notes.md": "---\ntitle: </script><img src=x>\n---\n[link](cases/Sealed/docs/staff.md)",
            "docs/plan.md": "# Plan"})
        case_record(root, "Sealed", "Sealed title", sensitivity="private", files={"docs/staff.md": "# Secret"})
        for num in (1, 2):
            write(root / f"memory/MEM-{num}.md", f"---\nid: MEM-{num}\nsensitivity: shared\n"
                  + ("sources: [A]\nsupersedes: MEM-2\n" if num == 1 else "") + "---\n")
        project = assets.Project(root)
        assets.rebuild(project, private_mode="include")
        with sync_playwright() as playwright, mock.patch.object(graph_view, "HTML_AGGREGATE_THRESHOLD", 3):
            browser = playwright.chromium.launch(executable_path=str(chrome), headless=True, args=[
                "--disable-background-networking", "--disable-component-update", "--disable-sync",
                "--host-resolver-rules=MAP * ~NOTFOUND", "--no-proxy-server", "--use-mock-keychain"])
            for lang in ("zh", "en"):
                os.environ["AGENTHELM_LANG"] = lang
                url = Path(graph_view.export(project)["path"]).as_uri()
                context = browser.new_context(offline=True, service_workers="block")
                check(context.new_page(), url, lang)
                context.close()
                print(lang, "offline graph verified")
            browser.close()


if __name__ == "__main__":
    main()
