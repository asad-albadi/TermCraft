#!/usr/bin/env python3
"""Native Hyprland regression: an off-workspace app must service UI commands.

Run against an AppImage or portable GUI on the affected real desktop. All state, commands and
window moves belong to a new isolated test instance; no user window is closed.
The test deliberately removes the former graphics environment workarounds.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time


def hypr(kind):
    return json.loads(subprocess.check_output(["hyprctl", kind, "-j"], text=True))


def move(address, workspace):
    # The Lua API accepts an explicit address, so focus cannot redirect this
    # diagnostic to an unrelated window. No workspace/view switch is requested.
    code = ("hl.dispatch(hl.dsp.window.move({window=" + json.dumps("address:" + address)
            + ",workspace=" + json.dumps(str(workspace)) + ",follow=false}))")
    subprocess.run(["hyprctl", "eval", code], check=True, capture_output=True, timeout=5)


def wait(predicate, seconds, description):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = predicate()
        if result:
            return result
        time.sleep(.1)
    raise AssertionError("Timed out: " + description)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    image = args.image.resolve(strict=True)
    args.evidence.mkdir(parents=True, exist_ok=False)
    occupied = {w["id"] for w in hypr("workspaces")}
    hidden = 90
    while hidden in occupied:
        hidden += 1
    env = os.environ.copy()
    for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "vblank_mode", "WINIT_UNIX_BACKEND"):
        env.pop(name, None)
    env["RUST_BACKTRACE"] = "1"
    original = None
    client = None
    report = {"image_sha256": hashlib.file_digest(image.open("rb"), "sha256").hexdigest(),
              "workarounds_removed": True, "hidden_commands": []}
    with tempfile.TemporaryDirectory(prefix="termcraft-hidden-") as temp:
        data = Path(temp) / "workspace"
        with (args.evidence / "startup.log").open("w") as log:
            process = subprocess.Popen([str(image), "--data-dir", str(data)], env=env,
                                       stdout=log, stderr=log, start_new_session=True)
            try:
                def owned_window():
                    for window in hypr("clients"):
                        pid = window.get("pid", 0)
                        try:
                            command = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
                            if (window.get("class") == "termcraft" and os.getpgid(pid) == process.pid
                                    and os.fsencode(data) in command):
                                return window
                        except (OSError, ProcessLookupError):
                            continue
                    return None
                client = wait(owned_window, 20, "owned native window startup")
                assert not client["xwayland"], "Requires native Wayland, not X11 fallback"
                original = client["workspace"]["id"]
                def assert_hidden():
                    window = owned_window()
                    active = {monitor["activeWorkspace"]["id"] for monitor in hypr("monitors")}
                    assert window and window["workspace"]["id"] == hidden and hidden not in active, \
                        "Diagnostic window must actually be on an inactive workspace"
                # Repeatedly expose and hide the same app. Dispatch creates a
                # terminal through the real IPC/UI queue, then the real shell
                # writes a marker. An IPC acknowledgement alone is insufficient.
                for cycle in range(3):
                    move(client["address"], hidden)
                    time.sleep(2)
                    assert_hidden()
                    marker = Path(temp) / f"response-{cycle}"
                    result = subprocess.run([str(image), "--data-dir", str(data), "--command",
                                             "printf responsive > " + str(marker)], env=env,
                                            capture_output=True, timeout=10)
                    assert result.returncode == 0, result.stderr.decode(errors="replace")
                    wait(lambda: marker.exists() and marker.read_text() == "responsive", 8,
                         "hidden UI must execute the dispatched command")
                    assert_hidden()
                    report["hidden_commands"].append({"cycle": cycle, "executed_while_hidden": True,
                                                      "inactive_workspace_verified": True})
                    move(client["address"], original)
                    time.sleep(.5)
                report["native_wayland"] = True
                report["passed"] = True
            finally:
                if client and original is not None:
                    try:
                        if owned_window():
                            move(client["address"], original)
                    except (OSError, subprocess.SubprocessError):
                        pass
                # The direct child has not been reaped, so its PID cannot be
                # reused. Retire its owned group even if that leader exited
                # early while leaving descendants behind.
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                (args.evidence / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
