"""Build a portable ZIP from a clean release checkout and fresh locked dependencies."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]


def collect(stage):
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(ROOT / name, stage / name)
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=stage, check=True)

    entries = {}

    def add(path, base):
        rel = path.relative_to(base).as_posix()
        if path.is_symlink() or not path.is_file() or rel in entries or ".." in path.parts:
            raise ValueError(f"Unexpected archive member {rel}")
        entries[rel] = path.read_bytes()
        return rel

    for pattern in ["LICENSE", "package.json", "package-lock.json", *package["files"]]:
        paths = sorted(ROOT.glob(pattern))
        if not paths:
            raise ValueError(f"Missing package file {pattern}")
        for path in paths:
            add(path, ROOT)
    guides = ROOT / "scripts" / "portable"
    for name in ("START.md", "START.ko.md"):
        add(guides / name, guides)

    notices = ["# Bundled packages", "", "The project license is in [LICENSE](LICENSE).", "",
               "| Package | Version | License | Files |", "|---|---|---|---|"]
    for key, meta in sorted(lock["packages"].items()):
        if not key:
            continue
        folder = stage / key
        if folder.parent != stage / "node_modules" or folder.is_symlink():
            raise ValueError(f"Review dependency layout for {key}")
        actual = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        if actual["name"] != folder.name or actual["version"] != meta["version"]:
            raise ValueError(f"Unexpected dependency {key}")
        links = []
        for path in sorted(folder.rglob("*")):
            if path.is_dir() and not path.is_symlink():
                continue
            rel = add(path, stage)
            if any(label in path.name.lower() for label in ("license", "notice", "copying")):
                links.append(f"[{path.name}]({rel})")
        if not links:
            raise ValueError(f"Missing license for {key}")
        notices.append("| " + " | ".join([folder.name, meta["version"], meta["license"],
                                         ", ".join(links)]) + " |")
    entries["THIRD_PARTY.md"] = ("\n".join(notices) + "\n").encode()
    entries["SHA256SUMS"] = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
                                    for name, data in sorted(entries.items())).encode()
    if len({name.casefold() for name in entries}) != len(entries):
        raise ValueError("Duplicate path on case-insensitive filesystems")
    return f"onscreenonly-{package['version']}-portable", entries


def build(out):
    with tempfile.TemporaryDirectory() as stage:
        name, entries = collect(Path(stage))
    timestamp = time.gmtime(int(os.environ.get("SOURCE_DATE_EPOCH", "315532800")))[:6]
    out.mkdir(parents=True, exist_ok=True)
    archive = out / (name + ".zip")
    with ZipFile(archive, "w") as bundle:
        for rel, data in sorted(entries.items()):
            info = ZipInfo(name + "/" + rel, timestamp)
            info.create_system = 3
            info.external_attr = (0o100755 if rel == "bin/onscreenonly.cjs" else 0o100644) << 16
            bundle.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    return archive


if __name__ == "__main__":
    print(build(ROOT / "dist"))
