import importlib.util
from pathlib import Path
import os
import subprocess
import shutil
import tempfile
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location("native", ROOT / "scripts/package-native-lifecycle.py")


def native():
    module = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(module)
    return module


class NativeQualification(unittest.TestCase):
    def test_appimage_maps_versioned_host_wayland_and_private_x11(self):
        startup = native().STARTUP
        image = {"wayland": True, "metadata": {"libraries": {"libX11.so.6": {"sha256": "a" * 64}}}}
        maps = ("1000-2000 r--p 0000 08:02 123 /usr/lib/x86_64-linux-gnu/libwayland-client.so.0.24.0\n"
                "2000-3000 r-xp 1000 08:02 123 /usr/lib/x86_64-linux-gnu/libwayland-client.so.0.24.0\n")
        with mock.patch.object(Path, "read_text", return_value=maps), mock.patch.object(
                startup, "mapped_library_file", create=True,
                return_value={"path": "/usr/lib/x86_64-linux-gnu/libwayland-client.so.0.24.0", "sha256": "b" * 64}) as identity:
            self.assertEqual(startup.appimage_libraries(42, Path("/tmp/appdir"), image), [])
        self.assertEqual(image["host_mapped"], {"libwayland-client.so.0": {
            "path": "/usr/lib/x86_64-linux-gnu/libwayland-client.so.0.24.0", "sha256": "b" * 64}})
        identity.assert_called_with(Path("/usr/lib/x86_64-linux-gnu/libwayland-client.so.0.24.0"), "08:02", "123")
        image["wayland"] = False
        with mock.patch.object(Path, "read_text", return_value="1000-2000 r-xp 0 08:02 124 /tmp/appdir/usr/lib/termcraft-appimage/libX11.so.6"), mock.patch.object(
                startup, "mapped_library_file", create=True, return_value={"path": "/tmp/appdir/usr/lib/termcraft-appimage/libX11.so.6", "sha256": "a" * 64}):
            self.assertEqual(startup.appimage_libraries(42, Path("/tmp/appdir"), image), ["libX11.so.6"])

    def test_appimage_retains_private_x11_location_and_hash_checks(self):
        startup = native().STARTUP
        image = {"wayland": False, "metadata": {"libraries": {"libX11.so.6": {"sha256": "a" * 64}}}}
        for location, digest in (("/tmp/appdir/usr/lib/termcraft-appimage/libX11.so.6", "b" * 64),
                                 ("/usr/lib/libX11.so.6", "a" * 64)):
            maps = f"1000-2000 r-xp 0 08:02 124 {location}"
            with self.subTest(location=location), mock.patch.object(Path, "read_text", return_value=maps), mock.patch.object(
                    startup, "mapped_library_file", return_value={"path": location, "sha256": digest}), self.assertRaises(ValueError):
                startup.appimage_libraries(42, Path("/tmp/appdir"), image)
        with mock.patch.object(Path, "read_text", return_value=""), self.assertRaisesRegex(ValueError, "private backend"):
            startup.appimage_libraries(42, Path("/tmp/appdir"), image)

    def test_appimage_rejects_missing_private_or_ambiguous_host_wayland(self):
        startup = native().STARTUP
        image = {"wayland": True, "metadata": {"libraries": {}}}
        for maps in ("", "1000-2000 r-xp 0 08:02 123 /tmp/appdir/usr/lib/termcraft-appimage/libwayland-client.so.0",
                     "1000-2000 r-xp 0 08:02 123 /usr/lib/libwayland-client.so.0.24.0 (deleted)",
                     "1000-2000 r-xp 0 08:02 123 /usr/lib/libwayland-client.so.0.24.0\n"
                     "2000-3000 r-xp 0 08:02 124 /usr/lib/other/libwayland-client.so.0.24.0"):
            with self.subTest(maps=maps), mock.patch.object(Path, "read_text", return_value=maps), mock.patch.object(
                    startup, "mapped_library_file", create=True,
                    side_effect=lambda path, *args: {"path": str(path), "sha256": "b" * 64}), self.assertRaises(ValueError):
                startup.appimage_libraries(42, Path("/tmp/appdir"), image)

    def test_mapped_library_file_checks_device_inode_and_hash(self):
        startup = native().STARTUP
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "libwayland-client.so.0.24.0"
            path.write_bytes(b"host library")
            st = path.stat()
            device = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}"
            expected = {"path": str(path.resolve()), "sha256": startup.sha256(path)}
            self.assertEqual(startup.mapped_library_file(path, device, str(st.st_ino)), expected)
            with self.assertRaises(ValueError):
                startup.mapped_library_file(path, device, str(st.st_ino + 1))
            with self.assertRaises(ValueError):
                startup.mapped_library_file(path, "00:00", str(st.st_ino))

    def test_mapped_library_file_accepts_only_btrfs_mount_device_alias(self):
        startup = native().STARTUP
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "escaped space" / "library"
            path.parent.mkdir()
            path.write_bytes(b"host library")
            inode = str(path.stat().st_ino)
            mountinfo = "42 1 0:9999 /@ / rw - btrfs /dev/example rw,subvolid=256\n"
            with mock.patch.object(startup, "mountinfo_text", create=True, return_value=mountinfo):
                self.assertEqual(startup.mapped_library_file(path, "00:270f", inode)["sha256"], startup.sha256(path))
            escaped = str(path.parent).replace(" ", r"\040")
            deepest = mountinfo.replace("0:9999", "0:9998") + f"43 42 0:9999 / {escaped} rw - btrfs /dev/example rw\n"
            with mock.patch.object(startup, "mountinfo_text", create=True, return_value=deepest):
                self.assertEqual(startup.mapped_library_file(path, "00:270f", inode)["sha256"], startup.sha256(path))
            for invalid in (mountinfo.replace("btrfs", "ext4"), mountinfo.replace("0:9999", "0:9998"),
                            mountinfo + f"43 42 0:9998 / {directory} rw - ext4 /dev/other rw\n",
                            mountinfo * 4097):
                with mock.patch.object(startup, "mountinfo_text", create=True, return_value=invalid), self.assertRaises(ValueError):
                    startup.mapped_library_file(path, "00:270f", inode)

    def test_private_version_is_numeric_and_strictly_lower(self):
        n = native()
        for original, previous in (("0.1.0", "0.0.0"), ("0.0.1", "0.0.0"), ("12.3.4", "12.3.3")):
            self.assertEqual(n.previous_version(original), previous)
        for invalid in ("0.0.0", "01.0.0", "0.1.0-beta"):
            with self.assertRaises(ValueError):
                n.previous_version(invalid)

    def test_patch_only_exact_root_version_and_lock_self_entry(self):
        n = native()
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name in ("Cargo.toml", "Cargo.lock"):
                data = (ROOT / name).read_bytes()
                (root / name).write_bytes(data)
            original = {name: (root / name).read_bytes() for name in ("Cargo.toml", "Cargo.lock")}
            version = n.DELIVERY.package_versions(ROOT)["harbor-workspace"]
            old = n.previous_version(version)
            patches = n.patch_version(root, version, old)
            for name, before in original.items():
                changed = (root / name).read_bytes()
                self.assertEqual(patches[name], {"before": n.digest(before), "after": n.digest(changed)})
                anchor = (('name = "harbor-workspace"\nlicense = "MIT"\n' if name == "Cargo.toml" else 'name = "harbor-workspace"\n')
                          + f'version = "{version}"').encode()
                self.assertEqual(changed, before.replace(anchor, anchor.replace(version.encode(), old.encode()), 1))

    def test_aggregate_refuses_missing_native_evidence(self):
        n = native()
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            with self.assertRaisesRegex(ValueError, "Lifecycle evidence"):
                n.DELIVERY.verify_native_evidence(ROOT, root / "missing", None, "linux", "0" * 40, "0.1.0", {}, {}, {})


    def test_trace_requires_successful_connect_to_specific_private_unix_socket(self):
        n = native()
        socket = Path("/tmp/owned/termcraft-release-wayland")
        line = b'  42 connect(9, {sa_family=AF_UNIX, sun_path="/tmp/owned/termcraft-release-wayland"}, 54) = 0'
        self.assertEqual(n.STARTUP.successful_wayland_connect(b"prefix\n" + line + b"\n", socket), line)
        for invalid in (line.replace(b"= 0", b"= -1 ECONNREFUSED"), line.replace(b"/owned/", b"/other/"),
                        line.replace(b"AF_UNIX", b"AF_INET")):
            self.assertIsNone(n.STARTUP.successful_wayland_connect(invalid, socket))

    def test_native_installer_refuses_a_non_hosted_environment_before_installing(self):
        n = native()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "absent"
            env = {key: value for key, value in os.environ.items() if key not in {"GITHUB_ACTIONS", "RUNNER_ENVIRONMENT"}}
            result = subprocess.run([sys.executable, n.__file__, "qualify", "--source", "0" * 40,
                                     "--platform", "linux", "--version", "0.1.0", "--dist", root,
                                     "--evidence", output, "--build-root", root, "--disposable-runner"],
                                    capture_output=True, env=env, timeout=15)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"requires a disposable GitHub-hosted runner", result.stderr)
            self.assertFalse(output.exists())


    @unittest.skipUnless(shutil.which("pwsh"), "requires PowerShell to run the standalone driver")
    def test_standalone_windows_driver_refuses_before_resolving_paths_without_qualification_state(self):
        env = {key: value for key, value in os.environ.items() if key not in {"GITHUB_ACTIONS", "RUNNER_ENVIRONMENT"}}
        for extra in ([], ["-PreviousArchive", "nonexistent.zip", "-UsePackageVersions"]):
            with self.subTest(extra=extra):
                result = subprocess.run(["pwsh", "-NoProfile", "-File", ROOT / "tests/windows-package-lifecycle.ps1",
                                         "-Archive", "standalone-archive-that-does-not-exist.zip", *extra],
                                        env=env, capture_output=True, timeout=20)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"disposable GitHub-hosted Windows runner", result.stderr)
                self.assertNotIn(b"Cannot find path", result.stderr)

    def test_fixture_values_are_fresh_and_passed_only_by_pipe(self):
        from unittest.mock import patch

        n = native()
        first, other = n.fixture_input(), n.fixture_input()
        self.assertTrue(set(first).isdisjoint(other))
        self.assertTrue(all(len(value) >= 32 for value in (*first, *other)))
        with tempfile.TemporaryDirectory() as work:
            with patch.object(n.STARTUP, "run", return_value=n.DELIVERY.FIXTURE_PROOF) as launch:
                with patch.object(n, "persistent", return_value={}):
                    n.fixture("fixture", Path(work), "verify", Path(work) / "log", first)
                args, kwargs = launch.call_args
                self.assertEqual(kwargs["input_bytes"], n.encode_fixture_input(first))
                self.assertTrue(all(value not in repr(args) for value in first))
