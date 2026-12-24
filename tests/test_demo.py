"""Check the site and the CLI a visitor gets from the quickstart."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from onscreenonly import __main__ as cli, __version__, read
from onscreenonly.render import node_env, system_chrome

ROOT = Path(__file__).resolve().parents[1]
NODE = os.environ.get("ONSCREENONLY_NODE", "node")
browser = pytest.mark.skipif(not os.environ.get("ONSCREENONLY_CHROMIUM"), reason="needs Chrome")


def test_demo_failure(monkeypatch, capsys):
    def unavailable(pages, **opts):
        return [{"markdown": "" if opts.get("verify_pixels") else "unverified text"}]

    monkeypatch.setattr(read, "read_pages", unavailable)
    assert cli.main(["demo"]) == 2
    output = capsys.readouterr()
    assert not output.out and "doctor" in output.err


def test_redirected_python_streams_use_utf8():
    def run(*args, data=""):
        return subprocess.run([sys.executable, "-m", "onscreenonly", *args], cwd=ROOT,
                              env=dict(os.environ, PYTHONIOENCODING="cp1252"),
                              input=data, capture_output=True, encoding="utf-8", timeout=30)

    name = "없는 파일.md"
    result = run("read", "--json", name)
    assert result.returncode == 2
    assert json.loads(result.stdout)[0]["name"] == name
    assert name in run("read", name).stderr
    request = json.dumps({"jsonrpc": "2.0", "id": "한글 확인", "method": "ping"}, ensure_ascii=False)
    result = run("mcp", data=request + "\n")
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"jsonrpc": "2.0", "id": "한글 확인", "result": {}}


@pytest.mark.parametrize("platform,relative", [
    ("win32", "Google/Chrome/Application/chrome.exe"),
    ("win32", "Microsoft/Edge/Application/msedge.exe"),
    ("darwin", "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
])
def test_user_browser_paths(monkeypatch, tmp_path, platform, relative):
    expected = str(tmp_path / relative)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(os.path, "expanduser", lambda path: str(tmp_path / "Applications"))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(os.path, "isfile", lambda path: path == expected)
    assert system_chrome() == expected
    monkeypatch.setenv("LOCALAPPDATA", ".")
    monkeypatch.setattr(os.path, "isfile", lambda path: not os.path.isabs(path))
    assert system_chrome() is None


@pytest.mark.skipif(not shutil.which("npm"), reason="needs npm")
def test_npm_package_contents(tmp_path):
    packed = subprocess.run([shutil.which("npm"), "pack", "--json", "--ignore-scripts", "--offline",
                             "--cache", str(tmp_path / "cache"), "--pack-destination", str(tmp_path)],
                            cwd=ROOT, check=True, capture_output=True, encoding="utf-8", timeout=60)
    [package] = json.loads(packed.stdout)
    paths = {file["path"] for file in package["files"]}
    assert package["version"] == __version__
    assert {"bin/onscreenonly.cjs", "onscreenonly/__main__.py", "onscreenonly/render.js",
            "onscreenonly/pixels.js", "onscreenonly/release-notes.html"} <= paths
    assert not any(path.startswith(("data/", "tests/", "docs/")) for path in paths)
    assert json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["private"] is True


@pytest.fixture
def launch(tmp_path):
    # Neither the calling project nor PYTHONPATH should supply the Python package.
    (tmp_path / "onscreenonly.py").write_text("raise RuntimeError('wrong module')")

    def run(*args, stdin="", status=0):
        result = subprocess.run([NODE, str(ROOT / "bin" / "onscreenonly.cjs"), *args],
                                cwd=tmp_path, env=dict(os.environ, PYTHONPATH=str(tmp_path)),
                                input=stdin, capture_output=True, encoding="utf-8", timeout=60)
        assert result.returncode == status, (result.stdout, result.stderr)
        return result.stdout
    return run


@browser
def test_quickstart(launch):
    doctor = launch("doctor")
    assert "MISS" not in doctor and "ok   local pixel check" in doctor
    before, after = launch("demo").split("2. Layout and pixel checks")
    assert "postponed" in before and "postponed" not in after
    assert "4 text nodes checked, 1 rejected" in after
    for part in (before, after):
        assert "Version 2.4" in part and "Linux and macOS" in part


@browser
def test_doctor_rejects_non_browser(monkeypatch, launch):
    monkeypatch.setenv("ONSCREENONLY_CHROMIUM", sys.executable)
    assert "MISS local pixel check" in launch("doctor", status=2)


@browser
def test_launcher_keeps_paths_streams_and_exit_codes(tmp_path, launch):
    name = "노트 1.md"
    (tmp_path / name).write_text("# 첫 실행", encoding="utf-8")
    results = json.loads(launch("read", "--json", name, "-", stdin="<h1>Second</h1>"))
    assert [page["markdown"] for page in results] == ["# 첫 실행", "# Second"]
    launch("read", "--concurrency", "0", name, status=3)
    msg = json.dumps({"id": 42, "method": "tools/list"}) + "\n"
    response = json.loads(launch("mcp", "--verify-pixels", stdin=msg))
    assert response["id"] == 42 and response["result"]["tools"][0]["name"] == "read_page"


@browser
def test_site():
    subprocess.run([NODE, str(Path(__file__).with_name("site.cjs"))],
                   env=node_env(), check=True, timeout=60)
