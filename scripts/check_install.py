"""Exercise npm, Python and portable installs outside the checkout with the host browser."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from build_portable import build

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
WINDOWS = os.name == "nt"


def check(command, cwd, env):
    def run(*args, data=""):
        result = subprocess.run([*command, *args], cwd=cwd, env=env, input=data, encoding="utf-8",
                                capture_output=True, timeout=90)
        if result.returncode:
            raise RuntimeError(f"{command} {args} failed ({result.returncode})\n{result.stdout}\n{result.stderr}")
        return result.stdout

    assert run("--version").strip() == "onscreenonly " + VERSION
    doctor = run("doctor")
    print(command, doctor, sep="\n", flush=True)
    assert "ok   local pixel check" in doctor
    layout, pixels = run("demo").split("2. Layout and pixel checks")
    assert "postponed" in layout and "postponed" not in pixels and "Version 2.4" in pixels
    assert "4 text nodes checked, 1 rejected" in pixels

    name = "설치 확인.md"
    (cwd / name).write_text("# 첫 실행", encoding="utf-8")
    pages = json.loads(run("read", "--json", name, "-", data="# 표준 입력\n"))
    assert [p["markdown"] for p in pages] == ["# 첫 실행", "# 표준 입력"], pages

    # Exercise an offset screenshot near the end of a very tall viewport.
    (cwd / name).write_text('<div style="height:36000px"></div>\n\nLast line\n', encoding="utf-8")
    env = dict(env, ONSCREENONLY_LONG_MARKDOWN="1")
    [long_page] = json.loads(run("read", "--verify-pixels", "--json", name))
    assert long_page["markdown"] == "Last line", long_page

    requests = [{"jsonrpc": "2.0", "id": key, "method": method}
                for key, method in [(1, "initialize"), ("확인", "ping"), (2, "tools/list")]]
    data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in requests)
    hello, ping, listing = map(json.loads, run("mcp", "--verify-pixels", data=data).splitlines())
    assert hello["result"]["serverInfo"]["version"] == VERSION
    assert ping["id"] == "확인" and ping["result"] == {}
    assert listing["result"]["tools"][0]["name"] == "read_page"


def main(tmp):
    npm = shutil.which("npm.cmd" if WINDOWS else "npm")
    if not npm:
        raise RuntimeError("Install npm to check the packages")
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    for name in ("PYTHONPATH", "NODE_PATH", "ONSCREENONLY_CHROMIUM", "ONSCREENONLY_PLAYWRIGHT",
                 "CHROMIUM_PATH", "PLAYWRIGHT_MODULE", "ONSCREENONLY_NO_SANDBOX"):
        env.pop(name, None)
    work = tmp / "sample project"
    work.mkdir()
    modules = tmp / "js" / "node_modules"
    subprocess.run([npm, "pack", "--ignore-scripts", "--pack-destination", tmp], cwd=ROOT, check=True)
    [tarball] = tmp.glob("*.tgz")
    subprocess.run([npm, "install", "--ignore-scripts", "--no-audit", "--no-fund",
                    "--prefix", modules.parent, tarball], cwd=tmp, check=True)
    check([modules / ".bin" / ("onscreenonly.cmd" if WINDOWS else "onscreenonly")], work, env)

    venv = tmp / "venv"
    subprocess.run([sys.executable, "-m", "venv", venv], cwd=tmp, check=True)
    scripts = venv / ("Scripts" if WINDOWS else "bin")
    python = scripts / ("python.exe" if WINDOWS else "python")
    subprocess.run([python, "-m", "pip", "install", "--no-deps", ROOT], cwd=tmp, check=True)
    check([scripts / ("onscreenonly.exe" if WINDOWS else "onscreenonly")], work,
          dict(env, NODE_PATH=str(modules)))

    archive = build(tmp)
    with ZipFile(archive) as bundle:
        bundle.extractall(tmp)
    extracted = tmp / archive.stem
    check(["node", extracted / "bin" / "onscreenonly.cjs"], work, env)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        main(Path(directory))
