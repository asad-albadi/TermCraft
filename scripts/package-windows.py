#!/usr/bin/env python3
"""Build and exercise the Windows Setup and self-extracting Portable EXEs."""

import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("startup", ROOT / "scripts/package-check-startup.py")
STARTUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STARTUP)
CHECKS = ["portable-extraction", "portable-refuses-replacement", "portable-gui-rdp",
          "setup-install", "setup-gui-rdp", "setup-refuses-duplicate",
          "setup-refuses-unsafe-uninstall", "setup-uninstall", "unrelated-data-preserved"]


def names(version):
    return tuple(f"TermCraft-v{version}-x86_64-{kind}.exe" for kind in ("Setup", "Portable"))


def known_folder(identifier):
    result = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.shell32.SHGetFolderPathW(None, identifier, None, 0, result):
        raise ValueError("Could not resolve the Windows per-user install folder.")
    return Path(result.value)


def invoke(image, args, *, success=True):
    result = subprocess.run([image, *args], timeout=180)
    if (result.returncode == 0) != success:
        raise ValueError(f"Unexpected {image.name} exit code {result.returncode}.")


def verify_image(root, expected_manifest):
    manifest = root / "PACKAGE-MANIFEST.json"
    if manifest.read_bytes() != expected_manifest:
        raise ValueError("Windows executable payload differs from the core manifest.")
    return STARTUP.verify(root, manifest)[1]


def launch(root, manifest, scratch, evidence, software_gl):
    scratch.mkdir()
    evidence.mkdir()
    staged = []
    try:
        environment = {**os.environ, "PATH": "", "LOCALAPPDATA": str(scratch / "local"),
                       "GALLIUM_DRIVER": "llvmpipe"}
        for name, digest in STARTUP.windows_software_gl_files().items():
            source, target = software_gl / name, root / name
            if STARTUP.sha256(source) != digest or target.exists():
                raise ValueError(f"Cannot stage the Windows graphics fixture: {name}")
            shutil.copyfile(source, target)
            staged.append(target)
        helper = root / "termcraft-rdp-engine.exe"
        STARTUP.rdp_session_probe(root / "harbor-workspace.exe", helper,
                                  manifest["files"][helper.name], scratch, environment,
                                  evidence, software_gl=True)
    finally:
        for target in staged:
            target.unlink()


def qualify(setup, portable, manifest_bytes, version, work, evidence, software_gl):
    flags = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-")
    extracted = work / "Relocated portable"
    invoke(portable, (*flags, f"/DIR={extracted}", f"/LOG={evidence / 'portable.log'}"))
    manifest = verify_image(extracted, manifest_bytes)
    launch(extracted, manifest, work / "portable startup", evidence / "portable", software_gl)
    invoke(portable, (*flags, f"/DIR={extracted}"), success=False)
    verify_image(extracted, manifest_bytes)

    suffix = f"{version}-x86_64"
    base = known_folder(0x1C) / "Programs" / "TermCraft"
    installed, registration = base / suffix, base / f"Setup-{suffix}"
    shortcut = known_folder(0x02) / f"TermCraft {suffix}.lnk"
    if any(path.exists() for path in (installed, registration, shortcut)):
        raise ValueError("The Windows qualification version is already present.")
    marker = work / "keep-user-data.txt"
    marker.write_bytes(b"TermCraft Windows uninstall fixture")
    uninstaller = registration / "unins000.exe"
    invoke(setup, (*flags, f"/LOG={evidence / 'setup.log'}"))
    try:
        if not shortcut.is_file() or not uninstaller.is_file():
            raise ValueError("Setup omitted its Start menu shortcut or Windows uninstaller.")
        manifest = verify_image(installed, manifest_bytes)
        launch(installed, manifest, work / "installed startup", evidence / "installed", software_gl)
        invoke(setup, flags, success=False)
        extra = installed / "additional-fixture.txt"
        extra.write_bytes(b"Do not delete additional files")
        try:
            invoke(uninstaller, (*flags, f"/LOG={evidence / 'uninstall-refused.log'}"), success=False)
            if not extra.is_file() or not shortcut.is_file() or not uninstaller.is_file():
                raise ValueError("A refused uninstall modified the installed package.")
        finally:
            extra.unlink()
    finally:
        if uninstaller.is_file():
            invoke(uninstaller, (*flags, f"/LOG={evidence / 'uninstall.log'}"))
    deadline = time.monotonic() + 15
    while any(path.exists() for path in (installed, registration, shortcut)):
        if time.monotonic() >= deadline:
            raise ValueError("Uninstall left a package, setup directory or shortcut.")
        time.sleep(0.1)
    if marker.read_bytes() != b"TermCraft Windows uninstall fixture":
        raise ValueError("Uninstall changed unrelated user data.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--iscc", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--software-gl", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    archive, output = args.archive.resolve(strict=True), args.output.resolve()
    match = re.fullmatch(r"TermCraft-(\d+\.\d+\.\d+)-windows-x86_64\.zip", archive.name)
    if not match:
        parser.error("Expected the canonical Windows x64 core ZIP.")
    version = match[1]
    compiler = args.iscc.resolve(strict=True)
    args.evidence.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="termcraft-windows-") as temporary:
        work = Path(temporary).resolve()
        unpack = work / "core"
        unpack.mkdir()
        STARTUP.extract(archive, unpack)
        payload, = unpack.iterdir()
        manifest_path = payload / "PACKAGE-MANIFEST.json"
        manifest_bytes = manifest_path.read_bytes()
        manifest = verify_image(payload, manifest_bytes)
        if manifest["version"] != version or manifest["architecture"] != "x86_64":
            raise ValueError("Unexpected Windows payload version or architecture.")
        for index, name in enumerate(names(version)):
            subprocess.run([compiler, f"/DAppVersion={version}", f"/DOutputName={Path(name).stem}",
                            f"/DOutputDir={work}", f"/DPayload={payload}",
                            f"/DScriptHash={STARTUP.sha256(payload / 'install-per-user.ps1')}",
                            f"/DManifestHash={STARTUP.sha256(manifest_path)}",
                            *(["/DPortable"] if index else []),
                            ROOT / "packaging/windows/release.iss"], check=True)
        setup, portable = (work / name for name in names(version))
        qualify(setup, portable, manifest_bytes, version, work, args.evidence.resolve(), args.software_gl.resolve())
        output.mkdir(parents=True, exist_ok=True)
        for image in (setup, portable):
            with image.open("rb") as source, (output / image.name).open("xb") as destination:
                shutil.copyfileobj(source, destination)
        observation = {
            "core_sha256": STARTUP.sha256(archive),
            "manifest_sha256": STARTUP.sha256(manifest_path),
            "artifacts": {image.name: STARTUP.sha256(image) for image in (setup, portable)},
            "checks": CHECKS,
        }
        (args.evidence / "verification.json").write_text(json.dumps(observation, indent=2) + "\n")


if __name__ == "__main__":
    main()
