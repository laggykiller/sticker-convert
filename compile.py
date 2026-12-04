#!/usr/bin/env python3
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from multiprocessing import cpu_count
from pathlib import Path

sys.path.append("./src")
from sticker_convert import __version__

CRYPTOGRAPHY_WIN_ARM_WHL = "cryptography @ https://github.com/khmyznikov/PyEnv-WoA-State/releases/download/cryptography-47.0.0-arm64/cryptography-47.0.0.dev1-cp311-abi3-win_arm64.whl"


def nuitka(python_bin: str, arch: str | None = None) -> None:
    cmd_list = [
        python_bin,
        "-m",
        "nuitka",
        "--standalone",
        "--follow-imports",
        "--assume-yes-for-downloads",
        "--include-package=socksio",
        "--include-data-files=src/sticker_convert/ios-message-stickers-template.zip=ios-message-stickers-template.zip",
        "--include-data-dir=src/sticker_convert/resources=resources",
        "--include-data-dir=src/sticker_convert/locales=locales",
        "--enable-plugin=tk-inter",
        "--include-package-data=signalstickers_client",
        "--noinclude-data-file=tcl/opt0.4",
        "--noinclude-data-file=tcl/http1.0",
        "--product-name=sticker-convert",
        "--company-name=laggykiller",
        f"--product-version={__version__}",
        f"--file-version={__version__}",
        "--copyright=GPL-2.0",
        f"--jobs={max(int(cpu_count() / 2), 1)}",
    ]

    if platform.system() == "Windows":
        cmd_list.append(
            "--windows-icon-from-ico=src/sticker_convert/resources/appicon.ico"
        )
    elif platform.system() == "Darwin":
        cmd_list.append("--disable-console")
        cmd_list.append("--macos-create-app-bundle")
        cmd_list.append("--macos-app-icon=src/sticker_convert/resources/appicon.icns")
        if arch is not None:
            cmd_list.append(f"--macos-target-arch={arch}")
        cmd_list.append(f"--macos-app-version={__version__}")
    else:
        cmd_list.append("--linux-icon=src/sticker_convert/resources/appicon.png")

    # Temporary fix for missing `av._cyutil` in PyAV >= 19
    # No long required if https://github.com/Nuitka/Nuitka/pull/4205 merged
    av_version = subprocess.run(
        [
            python_bin,
            "-c",
            "from importlib.metadata import version; print(version('av'))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    if int(av_version.split(".")[0]) >= 19:
        cmd_list.append("--include-module=av._cyutil")

    cmd_list.append("src/sticker-convert.py")
    subprocess.run(cmd_list, check=True)


def win_patch() -> None:
    for i in Path("sticker-convert.dist/av.libs").iterdir():
        file_path = Path("sticker-convert.dist", i.name)
        if file_path.is_file():
            os.remove(file_path)


def osx_patch() -> None:
    # https://github.com/pyinstaller/pyinstaller/issues/5154#issuecomment-1567603461
    sticker_bin = Path("sticker-convert.app/Contents/MacOS/sticker-convert")
    sticker_bin_cli = Path("sticker-convert.app/Contents/MacOS/sticker-convert-cli")
    sticker_bin.rename(sticker_bin_cli)
    with open(sticker_bin, "w+") as f:
        f.write("#!/bin/bash\n")
        f.write('cd "$(dirname "$0")"\n')
        f.write("open ./sticker-convert-cli")
    os.chmod(sticker_bin, 0o744)

    subprocess.run(
        ["codesign", "--force", "--deep", "-s", "-", "sticker-convert.app"], check=True
    )


def compile() -> None:
    arch = os.getenv("SC_COMPILE_ARCH")
    python_bin = str(Path(sys.executable).resolve())

    ios_stickers_path = "src/sticker_convert/ios-message-stickers-template"
    ios_stickers_zip = ios_stickers_path + ".zip"
    if Path(ios_stickers_zip).exists():
        os.remove(ios_stickers_zip)
    shutil.make_archive(ios_stickers_path, "zip", ios_stickers_path)

    shutil.rmtree("venv", ignore_errors=True)
    subprocess.run([python_bin, "-m", "venv", "venv"], check=True)
    if platform.system() == "Windows":
        python_bin = os.path.abspath("venv/Scripts/python.exe")
    else:
        python_bin = os.path.abspath("venv/bin/python")

    if platform.system() == "Windows" and platform.machine().lower() in (
        "arm64",
        "aarch64",
    ):
        if shutil.which("cargo") is None:
            raise RuntimeError("cargo required for building on Windows arm")
        with open("requirements.txt") as f:
            req = f.read()
        with open("requirements.txt", "w+") as f:
            for line in req.split("\n"):
                if "cryptography" not in line:
                    f.write(line + "\n")
                else:
                    f.write(CRYPTOGRAPHY_WIN_ARM_WHL + "\n")
    subprocess.run(
        [python_bin, "-m", "pip", "install", "--prefer-binary", ".[build]"], check=True
    )

    nuitka(python_bin, arch)

    if platform.system() == "Windows":
        win_patch()
    elif platform.system() == "Darwin":
        osx_patch()


if __name__ == "__main__":
    compile()
