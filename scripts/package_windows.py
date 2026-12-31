"""Build a portable ZIP from the Windows CPython installation and locked dependencies."""
import hashlib
import json
import os
import subprocess
import sys
import sysconfig
from base64 import urlsafe_b64encode
from importlib.metadata import distributions
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.base_prefix)
DEPS = ROOT / ".deps"
LAUNCHER = "启动笔记性.cmd"


def add_runtime(archive):
    for file in ("python.exe", "pythonw.exe", "python3.dll", "python314.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        archive.write(PYTHON / file, "PenMind/runtime/" + file)
    # Keep Tk and SQLite, but never ship global site-packages, pip or developer tools.
    for folder, patterns in (("DLLs", ("*.pyd", "*.dll")), ("Lib", ("**/*.py",)),
                             ("tcl", ("tcl8/**/*", "tcl8.6/**/*", "tk8.6/**/*"))):
        for pattern in patterns:
            for file in (PYTHON / folder).glob(pattern):
                rel = file.relative_to(PYTHON)
                if rel.parts[1] in {"site-packages", "test", "idlelib", "ensurepip", "venv", "turtledemo"} or "demos" in rel.parts:
                    continue
                if file.is_file():
                    archive.write(file, Path("PenMind/runtime") / rel)
    # Ignore registry paths and the target machine's Python environment.
    archive.writestr("PenMind/runtime/python314._pth", ".\nDLLs\nLib\n../app\n")


def add_dependencies(archive):
    # Copy only files listed in the installed wheels, never an entire local environment.
    installed = {d.name.lower().replace("_", "-"): d for d in distributions(path=[str(DEPS)])}
    for line in (ROOT / "requirements.lock").read_text("utf8").splitlines():
        name, version = line.split("==")
        dist = installed.get(name.lower().replace("_", "-"))
        if not dist or dist.version != version or not dist.files:
            raise RuntimeError(f"请按 requirements.lock 安装到 .deps，缺少 {line}")
        for entry in dist.files:
            if entry.suffix == ".pyc" or entry.name == "RECORD" or ".." in entry.parts:
                continue
            file = Path(entry.locate()).resolve()
            if not file.is_relative_to(DEPS) or not entry.hash or entry.hash.mode != "sha256":
                raise ValueError(f"无法验证依赖文件 {entry}")
            data = file.read_bytes()
            digest = urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            if entry.hash.value != digest:
                raise ValueError(f"依赖文件已变更 {entry}")
            archive.writestr("PenMind/app/.deps/" + entry.as_posix(), data)


def add_app(archive):
    archive.write(ROOT / LAUNCHER, "PenMind/" + LAUNCHER)
    guide = (ROOT / "README.md").read_text("utf8").split("## 第一份手记", 1)[0]
    archive.writestr("PenMind/使用说明.txt", guide.encode("utf-8-sig"))
    for file in ("run.py", "docs/03-烂笔头系统提示词.md", "dist/index.html", "dist/pen.svg"):
        archive.write(ROOT / file, "PenMind/app/" + file)
    for pattern in ("server/*.py", "dist/assets/*.js", "dist/assets/*.css"):
        for file in ROOT.glob(pattern):
            archive.write(file, Path("PenMind/app") / file.relative_to(ROOT))

    licenses = []
    packages = json.loads((ROOT / "package-lock.json").read_text("utf8"))["packages"]
    for path, info in packages.items():
        if path and not info.get("dev"):
            license_file = next(f for f in (ROOT / path).iterdir() if f.stem.lower() == "license")
            licenses.append(f"{path} {info['version']}\n{license_file.read_text('utf8')}")
    archive.writestr("PenMind/FRONTEND-LICENSES.txt", "\n\n".join(licenses))


def main():
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 14):
        raise SystemExit("请在 Windows 上使用 x64 Python 3.14 打包。")
    version = json.loads((ROOT / "package.json").read_text("utf8"))["version"]
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    target = release / f"PenMind-v{version}-windows-x64.zip"
    candidate = release / f"{uuid4().hex}.tmp"
    try:
        with ZipFile(candidate, "w", ZIP_DEFLATED) as archive:
            add_runtime(archive)
            add_dependencies(archive)
            add_app(archive)
        # Test the actual extracted files outside the checkout before replacing a good build.
        with TemporaryDirectory(prefix="PenMind 验收 ") as temp:
            with ZipFile(candidate) as archive:
                archive.extractall(temp)
            root = Path(temp) / "PenMind"
            env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "TCL_", "TK_"))}
            env.update(LOCALAPPDATA=str(Path(temp) / "profile"),
                       PATH=str(Path(os.environ["SystemRoot"]) / "System32"))
            subprocess.run([root / "runtime/python.exe", "-I", "-B", "-X", "utf8",
                            ROOT / "scripts/verify_windows.py"], env=env, cwd=root, check=True)
        candidate.replace(target)
    finally:
        candidate.unlink(missing_ok=True)
    with target.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    target.with_suffix(".zip.sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii")
    print(target, digest, sep="\n")


if __name__ == "__main__":
    main()
