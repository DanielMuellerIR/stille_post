#!/usr/bin/env python3
import hashlib
import io
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import launcher
import update
from update import Updater, UpdateError, PRODUCT, install_workspace, update_lock


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name).resolve()
        self.bundle = self.root / "stillepost/app/0.9.47"
        (self.bundle / "bin").mkdir(parents=True)
        (self.bundle / "bin/openssl").symlink_to(shutil.which("openssl"))
        self.private = self.root / "private.pem"
        self.public = self.bundle / "update-public.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(self.private)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "openssl",
                "pkey",
                "-in",
                str(self.private),
                "-pubout",
                "-out",
                str(self.public),
            ],
            check=True,
            capture_output=True,
        )
        (self.bundle / "linux-build.json").write_text('{"build":9047}')
        (self.bundle.parent / "current").symlink_to(self.bundle.name)
        self.manifest = self.root / "manifest"
        self.signature = self.root / "signature"
        self.data = {
            "product": PRODUCT,
            "channel": "stable",
            "arch": "x86_64",
            "build": 9048,
            "version": "0.9.48",
            "min_glibc": "2.39",
            "size": 10,
            "sha256": "0" * 64,
            "url": "https://github.com/DanielMuellerIR/stille_post/releases/download/v0.9.48/StillePost-linux.tar.gz",
        }
        # Die signierten Fixture-Manifeste modellieren ein Linux-x86_64-Paket.
        # Der Host-Loader wird weiterhin im gesonderten Linux-Test geprüft.
        self.enterContext(patch.object(update.platform, "machine", return_value="x86_64"))
        self.enterContext(patch.object(update.platform, "libc_ver", return_value=("glibc", "2.39")))
        self.updater = Updater(self.bundle)

    def sign(self):
        self.manifest.write_text(json.dumps(self.data))
        subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-sign",
                "-inkey",
                str(self.private),
                "-rawin",
                "-in",
                str(self.manifest),
                "-out",
                str(self.signature),
            ],
            check=True,
            capture_output=True,
        )

    def test_valid_signed_manifest(self):
        self.sign()
        self.assertEqual(
            self.updater.verify(self.manifest, self.signature)["build"], 9048
        )

    def test_tampered_manifest_is_rejected(self):
        self.sign()
        self.manifest.write_bytes(self.manifest.read_bytes() + b" ")
        with self.assertRaises(UpdateError):
            self.updater.verify(self.manifest, self.signature)

    def test_other_product_and_download_source_rejected_even_when_signed(self):
        for key, value in [
            ("product", "other"),
            ("url", "https://example.org/payload"),
            ("arch", "aarch64"),
            ("size", 2**40),
            ("build", True),
        ]:
            original = self.data[key]
            self.data[key] = value
            self.sign()
            with self.assertRaises(UpdateError):
                self.updater.verify(self.manifest, self.signature)
            self.data[key] = original

    def archive(self, name, kind=tarfile.REGTYPE):
        path = self.root / "bad.tar.gz"
        with tarfile.open(path, "w:gz") as tar:
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.REGTYPE:
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
            else:
                info.linkname = "/tmp/escape"
                tar.addfile(info)
        return path

    def test_traversal_and_links_rejected(self):
        for name, kind in [
            ("StillePost.AppDir/../escape", tarfile.REGTYPE),
            ("/absolute", tarfile.REGTYPE),
            ("StillePost.AppDir/link", tarfile.SYMTYPE),
            ("StillePost.AppDir/fifo", tarfile.FIFOTYPE),
        ]:
            dest = self.root / "dest"
            dest.mkdir(exist_ok=True)
            with self.assertRaises(UpdateError):
                Updater.extract(self.archive(name, kind), dest)

    def test_normal_archive_and_atomic_rollback(self):
        dest = self.root / "dest"
        dest.mkdir()
        Updater.extract(self.archive("StillePost.AppDir/bin/test"), dest)
        self.assertEqual((dest / "bin/test").read_bytes(), b"x")
        source = self.install_source("0.9.48", "exit 0\n")
        (self.bundle / "AppRun").touch()
        current = self.bundle.parent / "current"
        newer = self.bundle.parent / "0.9.48"
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            Updater(source).install_local()
            self.assertEqual(current.resolve(), newer)
            self.assertTrue(Updater(newer).rollback()["rolledBack"])
            self.assertEqual(current.resolve(), self.bundle)

    def test_failed_download_does_not_switch_version(self):
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):

            def fail(*args):
                raise OSError("fixture")

            self.updater.download = fail
            with self.assertRaises(OSError):
                self.updater.install()
            self.assertEqual((self.bundle.parent / "current").resolve(), self.bundle)
            self.assertTrue((self.bundle.parent / ".update-lock").is_file())
            with self.assertRaises(OSError):
                self.updater.install()  # Sperre ist nach dem Fehler wieder frei.

    def test_signed_install_activates_the_smoke_tested_version(self):
        version = self.data["version"]
        source = self.install_source(version, 'test "$1" = "--smoke-test"\n')
        (source / "linux-build.json").write_text(
            json.dumps({"build": self.data["build"]})
        )
        shutil.copy2(self.public, source / "update-public.pem")
        archive = self.root / "update.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(source, arcname="StillePost.AppDir")
        self.data.update(
            size=archive.stat().st_size,
            sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        )
        self.sign()
        downloads = {
            self.updater.feed: self.manifest,
            self.updater.feed + ".sig": self.signature,
            self.data["url"]: archive,
        }

        def copy_download(url, target, limit):
            shutil.copyfile(downloads[url], target)
            self.assertLessEqual(target.stat().st_size, limit)
            return target.stat().st_size

        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            with patch.object(self.updater, "download", side_effect=copy_download):
                self.assertTrue(self.updater.check()["available"])
                self.assertEqual(
                    self.updater.install(), {"installed": True, "version": version}
                )
            self.assertEqual((self.bundle.parent / "current").resolve().name, version)
            with self.assertRaisesRegex(UpdateError, "aktive App"):
                self.updater.install()
            with self.assertRaisesRegex(UpdateError, "aktive App"):
                self.updater.rollback()

    def install_source(self, version, app_run):
        source = self.root / f"source-{version}"
        (source / "bin").mkdir(parents=True)
        for name in ("install.sh", "launcher.py", "update.py", "stillepost.desktop"):
            shutil.copy2(pathlib.Path(__file__).parent / name, source)
        (source / "VERSION").write_text(version + "\n")
        (source / "AppRun").write_text("#!/bin/sh\n" + app_run)
        (source / "bin/stillepost-linux").write_text("#!/bin/sh\nexit 0\n")
        for name in ("AppRun", "bin/stillepost-linux"):
            (source / name).chmod(0o755)
        return source

    def install_environment(self):
        home = self.root / "home"
        home.mkdir()
        return dict(
            os.environ,
            HOME=str(home),
            XDG_DATA_HOME=str(self.root),
            STILLEPOST_SKIP_MODEL_SETUP="1",
        )

    def test_update_probes_cannot_load_an_inherited_only_dependency(self):
        version = "0.9.48"
        inherited = self.root / "host-lib"
        inherited.mkdir()
        (inherited / "libfixture.so").touch()
        probe = ('oldIFS=$IFS; IFS=:; for path in $LD_LIBRARY_PATH; do '
                 'if [ -e "$path/libfixture.so" ]; then exit 0; fi; done; IFS=$oldIFS; exit 42\n')
        for failing in ('--version', '--smoke-test'):
            with self.subTest(failing=failing):
                source = self.root / f"source-{version}"
                if source.exists():
                    shutil.rmtree(source)
                source = self.install_source(version, probe if failing == '--smoke-test' else 'exit 0\n')
                if failing == '--version':
                    (source / "bin/stillepost-linux").write_text("#!/bin/sh\n" + probe)
                (source / "linux-build.json").write_text(json.dumps({"build": self.data["build"]}))
                shutil.copy2(self.public, source / "update-public.pem")
                archive = self.root / "update.tar.gz"
                with tarfile.open(archive, "w:gz") as tar:
                    tar.add(source, arcname="StillePost.AppDir")
                self.data.update(size=archive.stat().st_size,
                                 sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
                self.sign()
                downloads = {self.updater.feed: self.manifest, self.updater.feed + ".sig": self.signature,
                             self.data["url"]: archive}

                def copy_download(url, target, _limit):
                    return shutil.copyfile(downloads[url], target).stat().st_size

                with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root), "LD_LIBRARY_PATH": str(inherited)}), \
                        patch.object(self.updater, "download", side_effect=copy_download):
                    with self.assertRaises(subprocess.CalledProcessError) as error:
                        self.updater.install()
                    self.assertEqual(error.exception.cmd[1], failing)
                    self.assertEqual(error.exception.returncode, 42)
                self.assertEqual((self.bundle.parent / "current").resolve(), self.bundle)

    def test_local_installer_quotes_paths_and_ignores_relative_xdg_data_home(self):
        source = self.install_source("0.9.48", 'printf "%s" "$1"\n')
        env = self.install_environment()
        home = pathlib.Path(env["HOME"])
        unusual = self.root / r"""home & "quotes" 'apostrophe' \ dollar$ percent%"""
        home.rename(unusual)
        env.update(HOME=str(unusual), XDG_DATA_HOME="relative")
        subprocess.run([source / "install.sh"], env=env, cwd=source, check=True, capture_output=True)

        data = unusual / ".local/share"
        wrapper = unusual / ".local/bin/stillepost"
        result = subprocess.run([wrapper, "--cli"], env=env, cwd=self.root, check=True, capture_output=True)
        self.assertEqual(result.stdout, b"--cli")
        self.assertTrue((data / "stillepost/app/current").is_symlink())
        self.assertFalse((source / "relative").exists())
        desktop = (data / f"applications/{PRODUCT}.desktop").read_text()
        self.assertIn('percent%%/.local/bin/stillepost"', desktop)
        self.assertIn("percent%/.local/share/stillepost/app/current/icon.png", desktop)

    def test_local_installer_follows_a_relocated_data_home(self):
        source = self.install_source("0.9.48", 'printf "%s" "$1"\n')
        env = self.install_environment()
        first = self.root / "first-data"
        first.mkdir()
        link = self.root / "linked-data"
        link.symlink_to(first)
        env["XDG_DATA_HOME"] = str(link)
        subprocess.run([source / "install.sh"], env=env, check=True, capture_output=True)

        second = first.rename(self.root / "second-data")
        link.unlink()
        link.symlink_to(second)
        wrapper = pathlib.Path(env["HOME"]) / ".local/bin/stillepost"
        result = subprocess.run([wrapper, "--cli"], env=env, check=True, capture_output=True)
        self.assertEqual(result.stdout, b"--cli")
        desktop = (link / f"applications/{PRODUCT}.desktop").read_text()
        self.assertIn(f"Icon={link}/stillepost/app/current/icon.png", desktop)

    def test_updated_launcher_migrates_generated_starter_before_relocation(self):
        source = self.install_source("0.9.48", 'if [ -n "${STILLEPOST_STARTUP_ACK:-}" ]; then printf ready > "$STILLEPOST_STARTUP_ACK"; else printf "%s" "$1"; fi\n')
        env = self.install_environment()
        home_with_specials = self.root / "home %name"
        home_with_specials.mkdir()
        env["HOME"] = str(home_with_specials)
        first = self.root / "physical %dir"
        first.mkdir()
        link = self.root / "linked %dir"
        link.symlink_to(first)
        env["XDG_DATA_HOME"] = str(link)
        subprocess.run([source / "install.sh"], env=env, check=True, capture_output=True)
        wrapper = home_with_specials / ".local/bin/stillepost"
        desktop = link / f"applications/{PRODUCT}.desktop"
        # Unabhängige historische Alt-Fixtures (physischer Zielpfad mit Leerzeichen und %).
        historical_wrapper = (
            "#!/bin/sh\n"
            f"exec python3 '{first}/stillepost/app/current/launcher.py' \"$@\"\n"
        )
        historical_desktop = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Stille Post\n"
            "Comment=Lokales Diktat mit Whisper\n"
            f'Exec="{home_with_specials.as_posix().replace("%", "%%")}/.local/bin/stillepost"\n'
            f"Icon={first}/stillepost/app/current/icon.png\n"
            "Terminal=false\n"
            "Categories=Utility;Audio;\n"
            "StartupWMClass=stillepost\n"
        )
        expected_wrapper = (
            "#!/bin/sh\n"
            f"exec python3 '{link}/stillepost/app/current/launcher.py' \"$@\"\n"
        )
        expected_desktop = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Stille Post\n"
            "Comment=Lokales Diktat mit Whisper\n"
            f'Exec="{home_with_specials.as_posix().replace("%", "%%")}/.local/bin/stillepost"\n'
            f"Icon={link}/stillepost/app/current/icon.png\n"
            "Terminal=false\n"
            "Categories=Utility;Audio;\n"
            "StartupWMClass=stillepost\n"
        )
        wrapper.write_text(historical_wrapper, encoding="utf-8")
        desktop.write_text(historical_desktop, encoding="utf-8")
        subprocess.run([wrapper], env=env, check=True, capture_output=True)
        self.assertEqual(wrapper.read_text(encoding="utf-8"), expected_wrapper)
        self.assertEqual(desktop.read_text(encoding="utf-8"), expected_desktop)
        # Bereits migrierte Dateien bleiben bei einem zweiten Start unverändert.
        subprocess.run([wrapper], env=env, check=True, capture_output=True)
        self.assertEqual(wrapper.read_text(encoding="utf-8"), expected_wrapper)
        self.assertEqual(desktop.read_text(encoding="utf-8"), expected_desktop)
        second = first.rename(self.root / "moved %dir")
        link.unlink()
        link.symlink_to(second)
        result = subprocess.run([wrapper, "--cli"], env=env, check=True, capture_output=True)
        self.assertEqual(result.stdout, b"--cli")

    def test_migration_preserves_manually_edited_desktop_entry(self):
        source = self.install_source("0.9.48", 'printf ready > "$STILLEPOST_STARTUP_ACK"\n')
        env = self.install_environment()
        first = self.root / "physical"
        first.mkdir()
        link = self.root / "linked"
        link.symlink_to(first)
        env["XDG_DATA_HOME"] = str(link)
        subprocess.run([source / "install.sh"], env=env, check=True, capture_output=True)
        desktop = link / f"applications/{PRODUCT}.desktop"
        custom = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Stille Post\n"
            "Comment=Lokales Diktat mit Whisper\n"
            f'Exec="{env["HOME"]}/.local/bin/stillepost"\n'
            f"Icon={first}/stillepost/app/current/icon.png\n"
            "Terminal=false\n"
            "Categories=Utility;Audio;\n"
            "StartupWMClass=stillepost\n"
            "Hidden=true\n"
        )
        desktop.write_text(custom, encoding="utf-8")
        wrapper = pathlib.Path(env["HOME"]) / ".local/bin/stillepost"
        subprocess.run([wrapper], env=env, check=True, capture_output=True)
        self.assertEqual(desktop.read_text(encoding="utf-8"), custom)

    def test_local_installer_rejects_library_path_separators_before_copying(self):
        source = self.install_source("0.9.48", "exit 0\n")
        env = self.install_environment()
        for separator in ":;":
            with self.subTest(separator=separator):
                data = self.root / f"bad{separator}data"
                result = subprocess.run([source / "install.sh"], env=dict(env, XDG_DATA_HOME=str(data)),
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Doppelpunkt noch Semikolon", result.stderr)
                self.assertFalse(data.exists())

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("cc"), "Benötigt Linux und cc")
    def test_bundle_requires_its_shared_library_and_rejects_colon_path(self):
        source = self.install_source("0.9.48", "exit 0\n")
        shutil.copy2(pathlib.Path(__file__).with_name("AppRun"), source)
        lib = source / "lib"
        lib.mkdir()
        subprocess.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", str(lib / "libfixture.so")],
                       input=b"int fixture(void) { return 0; }", check=True)
        executable = source / "bin/stillepost-linux"
        subprocess.run(["cc", "-x", "c", "-", "-L", str(lib), "-lfixture", "-o", str(executable)],
                       input=b"int fixture(void); int main(void) { return fixture(); }", check=True)
        self.assertNotEqual(subprocess.run([executable], capture_output=True).returncode, 0)
        subprocess.run([source / "AppRun", "--cli"], check=True)
        inherited = lib.rename(self.root / "host-library")
        with patch.dict(os.environ, {"LD_LIBRARY_PATH": str(inherited)}):
            subprocess.run([executable], check=True)
            with self.assertRaises(subprocess.CalledProcessError):
                Updater._probe_local_bundle(source)
        source = source.rename(self.root / "source:colon")
        result = subprocess.run([source / "AppRun", "--cli"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Doppelpunkt noch Semikolon", result.stderr)

    def test_local_installer_resumes_failed_model_setup_without_reactivation(self):
        env = self.install_environment()
        (self.bundle / "AppRun").touch()
        env["STILLEPOST_SKIP_MODEL_SETUP"] = "0"
        version = "0.9.48"
        source = self.install_source(version, "exit 0\n")
        (source / "VERSION").write_bytes(b" 0.9.48 \r\n")
        model_marker = self.root / "model-attempt"
        env["STILLEPOST_TEST_MODEL_ATTEMPT"] = str(model_marker)
        (source / "setup-models.py").write_text(
            "from pathlib import Path\nimport os, sys\n"
            "marker = Path(os.environ['STILLEPOST_TEST_MODEL_ATTEMPT'])\n"
            "if not marker.exists():\n    marker.touch()\n    sys.exit(1)\n"
        )

        command = [source / "install.sh"]
        self.assertNotEqual(
            subprocess.run(command, env=env, capture_output=True).returncode, 0
        )
        current = self.bundle.parent / "current"
        installed = current.resolve()
        self.assertEqual(installed.name, version)
        generation = (self.bundle.parent / "previous-version").read_bytes()
        launcher = self.root / "home/.local/bin/stillepost"
        launcher.unlink()

        # Ein später gebautes Archiv kann dieselbe Versionsnummer tragen. Der
        # Desktop-Eintrag muss zum bereits installierten Paket gehören.
        (source / "stillepost.desktop").write_text(
            "[Desktop Entry]\nName=Not Installed\n"
        )

        result = subprocess.run(command, env=env, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertIn("vervollständigt", result.stdout.decode())
        desktop = (
            self.root / "applications/io.github.danielmuellerir.stillepost.desktop"
        )
        self.assertIn("Name=Stille Post", desktop.read_text())
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertEqual(current.resolve(), installed)
        self.assertEqual(
            (self.bundle.parent / "previous-version").read_bytes(), generation
        )
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            Updater(installed).rollback()
            with self.assertRaises(UpdateError):
                Updater(source).install_local()
        self.assertEqual(current.resolve(), self.bundle)

    def test_late_launcher_failure_preserves_concurrent_local_install(self):
        env = self.install_environment()
        (self.bundle.parent / "current").unlink()
        newer = self.install_source("0.9.49", 'touch "$STILLEPOST_STARTUP_ACK"\n')
        starting = self.install_source(
            "0.9.48", '"$STILLEPOST_TEST_INSTALLER"\nexit 1\n'
        )
        env["STILLEPOST_TEST_INSTALLER"] = str(newer / "install.sh")
        subprocess.run(
            [starting / "install.sh"], env=env, check=True, capture_output=True
        )

        result = subprocess.run(
            [self.root / "home/.local/bin/stillepost"],
            env=env,
            capture_output=True,
            timeout=15,
        )

        current = self.bundle.parent / "current"
        self.assertEqual(current.resolve().name, "0.9.49")
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_launcher_rolls_back_when_the_failing_version_is_still_active(self):
        env = self.install_environment()
        previous = self.install_source("0.9.48", 'touch "$STILLEPOST_STARTUP_ACK"\n')
        newer = self.install_source("0.9.49", "exit 1\n")
        for source in (previous, newer):
            subprocess.run(
                [source / "install.sh"], env=env, check=True, capture_output=True
            )

        result = subprocess.run(
            [self.root / "home/.local/bin/stillepost"],
            env=env,
            capture_output=True,
            timeout=15,
        )

        self.assertEqual((self.bundle.parent / "current").resolve().name, "0.9.48")
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_launcher_rolls_back_after_apprun_cannot_spawn(self):
        env = self.install_environment()
        previous = self.install_source("0.9.48", 'touch "$STILLEPOST_STARTUP_ACK"\n')
        newer = self.install_source("0.9.49", "exit 0\n")
        with patch.dict(os.environ, env):
            Updater(previous).install_local()
            Updater(newer).install_local()
        current = self.bundle.parent / "current"
        self.assertEqual(current.resolve().name, "0.9.49")
        (current / "AppRun").chmod(0o644)

        result = subprocess.run(
            [sys.executable, current / "launcher.py"],
            env=env,
            capture_output=True,
            timeout=15,
        )

        self.assertEqual(current.resolve().name, "0.9.48")
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_launcher_diagnostics_bypass_gui_start_check(self):
        for flag in ("--key-event-probe", "--hotkey-probe", "--pipeline-test"):
            with self.subTest(flag=flag), patch.object(sys, "argv", ["launcher.py", flag]), \
                    patch.object(launcher.subprocess, "call", return_value=7) as direct, \
                    patch.object(launcher, "start_and_wait") as gui:
                self.assertEqual(launcher.main(), 7)
                self.assertEqual(direct.call_args.args[0][1:], [flag])
                gui.assert_not_called()
        with patch.object(sys, "argv", ["launcher.py", "--key-event-probe"]), \
                patch.object(launcher.subprocess, "call", side_effect=OSError), \
                patch.object(launcher, "start_and_wait") as gui:
            self.assertEqual(launcher.main(), 1)
            gui.assert_not_called()

    def test_launcher_timeout_signals_the_unreaped_process_group(self):
        child = MagicMock(pid=321)
        child.poll.return_value = None
        operations = []
        child.wait.side_effect = lambda: operations.append("wait")
        with patch.object(launcher.subprocess, "Popen", return_value=child) as spawn, \
                patch.object(launcher.time, "monotonic", side_effect=[0, 0, 15]), \
                patch.object(launcher.time, "sleep"), \
                patch.object(launcher.os, "killpg", side_effect=lambda *args: operations.append(args)):
            self.assertFalse(launcher.start_and_wait(self.bundle))
        self.assertTrue(spawn.call_args.kwargs["start_new_session"])
        self.assertEqual(operations, [(321, signal.SIGTERM), (321, signal.SIGKILL), "wait"])

    def test_launcher_accepts_start_confirmation_at_timeout_boundary(self):
        def finish_start(_):
            pathlib.Path(spawn.call_args.kwargs["env"]["STILLEPOST_STARTUP_ACK"]).touch()

        child = MagicMock()
        child.poll.return_value = None
        with patch.object(launcher.subprocess, "Popen", return_value=child) as spawn, \
                patch.object(launcher.time, "monotonic", side_effect=[0, 0, 15]), \
                patch.object(launcher.time, "sleep", side_effect=finish_start), \
                patch.object(launcher.os, "killpg") as kill:
            self.assertTrue(launcher.start_and_wait(self.bundle))
        kill.assert_not_called()

    def test_launcher_accepts_successful_handoff_at_timeout_boundary(self):
        child = MagicMock()
        child.poll.side_effect = [None, 0]
        with patch.object(launcher.subprocess, "Popen", return_value=child), \
                patch.object(launcher.time, "monotonic", side_effect=[0, 0, 15]), \
                patch.object(launcher.time, "sleep"), \
                patch.object(launcher.os, "killpg") as kill:
            self.assertTrue(launcher.start_and_wait(self.bundle))
        kill.assert_not_called()

    def test_launcher_checks_handoff_ack_after_group_shutdown(self):
        for payload, expected in (
            ("handoff", launcher.StartupStatus.STARTED),
            ("ready", launcher.StartupStatus.FAILED),
            ("starting", launcher.StartupStatus.FAILED),
            ("", launcher.StartupStatus.FAILED),
            (None, launcher.StartupStatus.FAILED),
        ):
            with self.subTest(payload=payload):
                child = MagicMock(pid=321)
                child.poll.return_value = None

                def finish():
                    if payload is not None:
                        pathlib.Path(
                            spawn.call_args.kwargs["env"]["STILLEPOST_STARTUP_ACK"]
                        ).write_text(payload, encoding="utf-8")
                    return 0

                child.wait.side_effect = finish
                with patch.object(launcher.subprocess, "Popen", return_value=child) as spawn, \
                        patch.object(launcher.time, "monotonic", side_effect=[0, 0, 15]), \
                        patch.object(launcher.time, "sleep"), patch.object(launcher.os, "killpg"):
                    outcome = launcher.start_and_wait(self.bundle)
                    self.assertIs(outcome, expected)
                    self.assertEqual(bool(outcome), expected is launcher.StartupStatus.STARTED)

    def test_launcher_extends_deadline_once_after_primary_takeover(self):
        # Nach einer späten Primärübernahme ("starting" bei t=10s) bekommt die
        # neue Instanz eine frische 15s-Frist (bis t=25s) für "ready".
        step = {"count": 0}

        def advance(_):
            ack = pathlib.Path(spawn.call_args.kwargs["env"]["STILLEPOST_STARTUP_ACK"])
            step["count"] += 1
            if step["count"] == 1:
                ack.write_text("starting", encoding="utf-8")
            elif step["count"] == 2:
                ack.write_text("ready", encoding="utf-8")

        child = MagicMock(pid=456)
        child.poll.return_value = None
        # t=0 (Start) -> t=0 (Loop 1, noch leer) -> sleep1 schreibt "starting" ->
        # t=10 (Loop 2, "starting" verlängert Frist auf 10+15=25) ->
        # sleep2 schreibt "ready" -> t=18 (Loop 3, < 25, "ready" erkannt).
        with patch.object(launcher.subprocess, "Popen", return_value=child) as spawn, \
                patch.object(launcher.time, "monotonic", side_effect=[0, 0, 10, 10, 18]), \
                patch.object(launcher.time, "sleep", side_effect=advance), \
                patch.object(launcher.os, "killpg") as kill:
            outcome = launcher.start_and_wait(self.bundle)
            self.assertIs(outcome, launcher.StartupStatus.STARTED)
        kill.assert_not_called()

        # Bleibt "starting" über die verlängerte Frist hinaus stehen, bricht
        # der Launcher trotzdem ab.
        stuck = MagicMock(pid=457)
        stuck.poll.return_value = None
        stuck.wait.return_value = -9

        def write_starting(_):
            ack = pathlib.Path(spawn_stuck.call_args.kwargs["env"]["STILLEPOST_STARTUP_ACK"])
            ack.write_text("starting", encoding="utf-8")

        with patch.object(launcher.subprocess, "Popen", return_value=stuck) as spawn_stuck, \
                patch.object(launcher.time, "monotonic", side_effect=[0, 0, 10, 10, 25]), \
                patch.object(launcher.time, "sleep", side_effect=write_starting), \
                patch.object(launcher.os, "killpg") as kill_stuck:
            outcome = launcher.start_and_wait(self.bundle)
            self.assertIs(outcome, launcher.StartupStatus.FAILED)
        self.assertTrue(kill_stuck.called)

    def test_launcher_keeps_active_version_when_handoff_to_silent_socket_fails(self):
        import socket as sockmod

        env = self.install_environment()
        previous = self.install_source("0.9.48", 'printf ready > "$STILLEPOST_STARTUP_ACK"\n')
        # Simuliert eine neue Version, die sich mit einem verzögerten/stummen
        # Vorgänger-Socket verbindet und nach erschöpftem Retry-Budget mit
        # HANDOFF_FAILED_EXIT_CODE (75) endet.
        newer_script = (
            'python3 - "$STILLEPOST_TEST_SOCKET" <<\'PY\'\n'
            'import socket, sys\n'
            's = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n'
            's.settimeout(0.2)\n'
            's.connect(sys.argv[1])\n'
            's.sendall(b"show")\n'
            'try:\n'
            '    s.recv(16)\n'
            'except TimeoutError:\n'
            '    sys.exit(75)\n'
            'sys.exit(1)\n'
            'PY\n'
        )
        newer = self.install_source("0.9.49", newer_script)
        for source in (previous, newer):
            subprocess.run(
                [source / "install.sh"], env=env, check=True, capture_output=True
            )
        current = self.bundle.parent / "current"
        self.assertEqual(current.resolve().name, "0.9.49")

        with tempfile.TemporaryDirectory(prefix="sp-sock-") as sock_dir:
            socket_path = os.path.join(sock_dir, "stillepost")
            server = sockmod.socket(sockmod.AF_UNIX, sockmod.SOCK_STREAM)
            server.bind(socket_path)
            server.listen(1)
            try:
                env["STILLEPOST_TEST_SOCKET"] = socket_path
                result = subprocess.run(
                    [self.root / "home/.local/bin/stillepost"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
            finally:
                server.close()

        self.assertEqual(result.returncode, launcher.HANDOFF_FAILED_EXIT_CODE)
        self.assertEqual(current.resolve().name, "0.9.49")
        self.assertIn("bleibt unverändert", result.stderr)

    def test_rollback_checks_the_activation_even_after_switching_back(self):
        source = self.install_source("0.9.48", "exit 0\n")
        (self.bundle / "AppRun").touch()
        current = self.bundle.parent / "current"
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            starting_activation = self.updater.activation()
            Updater(source).install_local()
            Updater(current).rollback()
            self.assertEqual(current.resolve(), self.bundle)
            with self.assertRaisesRegex(UpdateError, "inzwischen gewechselt"):
                self.updater.rollback(starting_activation)
            self.assertEqual(current.resolve(), self.bundle)
            self.assertEqual(Updater(current).rollback()["version"], "0.9.48")

    def test_rollback_and_local_installer_share_the_update_lock(self):
        source = self.install_source("0.9.48", "exit 0\n")
        root = self.bundle.parent
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}), update_lock(
            root
        ):
            for action in (
                self.updater.install,
                Updater(source).install_local,
                self.updater.rollback,
            ):
                with self.assertRaisesRegex(UpdateError, "andere Aktualisierung"):
                    action()
        self.assertEqual((root / "current").resolve(), self.bundle)
        self.assertFalse((root / "0.9.48").exists())

    def test_failed_activation_preserves_the_existing_rollback(self):
        source = self.install_source("0.9.48", "exit 0\n")
        root = self.bundle.parent
        previous = root / "0.9.46"
        previous.mkdir()
        (previous / "AppRun").touch()
        (root / "previous-version").write_text(previous.name + "\n")
        current = root / "current"
        replace = os.replace

        def fail_current_replacement(source_path, target_path):
            if target_path == current:
                raise OSError("fixture")
            replace(source_path, target_path)

        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            with patch("update.os.replace", side_effect=fail_current_replacement):
                with self.assertRaisesRegex(OSError, "fixture"):
                    Updater(source).install_local()
            self.assertEqual(current.resolve(), self.bundle)
            self.assertFalse((root / "0.9.48").exists())
            self.updater.rollback()
            self.assertEqual(current.resolve(), previous)

    def test_unusable_content_length_still_checks_downloaded_bytes(self):
        response = MagicMock()
        response.headers = {"Content-Length": "unknown"}
        response.__enter__.return_value = response
        response.read.side_effect = [b"local", b""]
        with patch.object(self.updater.opener, "open", return_value=response):
            self.assertEqual(
                self.updater.download(self.data["url"], self.root / "download", 5), 5
            )
            response.read.side_effect = [b"larger"]
            with self.assertRaisesRegex(UpdateError, "Download zu groß"):
                self.updater.download(self.data["url"], self.root / "oversized", 5)
            response.read.reset_mock()
            response.headers["Content-Length"] = "6"
            with self.assertRaisesRegex(UpdateError, "Download zu groß"):
                self.updater.download(
                    self.data["url"], self.root / "declared-oversized", 5
                )
            response.read.assert_not_called()

    def test_install_can_resume_after_process_exits_between_publish_and_activation(
        self,
    ):
        source = self.install_source("0.9.48", "exit 0\n")
        root = self.bundle.parent
        current = root / "current"
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            pid = os.fork()
            if pid == 0:
                with patch.object(
                    Updater, "_switch", side_effect=lambda *_: os._exit(91)
                ):
                    Updater(source).install_local()
                os._exit(92)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 91)
            self.assertEqual(current.resolve(), self.bundle)
            self.assertTrue((root / "0.9.48").is_dir())

            self.assertEqual(Updater(source).install_local()["version"], "0.9.48")
            self.assertEqual(current.resolve(), root / "0.9.48")
            self.assertFalse((root / ".pending-install").exists())

    def test_recovery_removes_workspace_on_both_sides_of_publishing(self):
        root = self.bundle.parent
        target = root / "0.9.48"
        current = root / "current"

        for published in (False, True):
            with self.subTest(published=published):
                pid = os.fork()
                if pid == 0:
                    with update_lock(root), install_workspace(root, ".update-") as work:
                        (work / "package.tar.gz").write_bytes(b"fixture archive")
                        stage = work / "app"
                        stage.mkdir()
                        if published:
                            with patch.object(Updater, "_switch", side_effect=lambda *_: os._exit(91)):
                                self.updater._publish(stage, target)
                        else:
                            with patch.object(pathlib.Path, "rename", side_effect=lambda *_: os._exit(91)):
                                self.updater._publish(stage, target)
                    os._exit(92)
                _, status = os.waitpid(pid, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), 91)
                self.assertEqual(current.resolve(), self.bundle)
                self.assertEqual(target.is_dir(), published)
                work, = [path for path in root.glob(".update-*") if path.is_dir()]
                self.assertTrue((work / "package.tar.gz").is_file())

                with update_lock(root):
                    self.assertEqual(current.resolve(), self.bundle)
                    self.assertFalse(target.exists())
                    self.assertFalse(work.exists())
                    self.assertFalse((root / ".pending-install").exists())

    def test_app_root_symlink_is_canonical_for_activation_and_resume(self):
        source = self.install_source("0.9.47", "exit 0\n")
        (self.bundle / "VERSION").write_text("0.9.47\n")
        shutil.copy2(source / "bin/stillepost-linux", self.bundle / "bin/stillepost-linux")
        root = self.bundle.parent
        relocated = self.root / "relocated-apps"
        root.rename(relocated)
        root.symlink_to(relocated, target_is_directory=True)
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            self.assertEqual(Updater(self.bundle).activation(), 0)
            self.assertTrue(Updater(source).install_local()["resumed"])

    def test_first_activation_survives_exit_before_journal_cleanup_with_linked_root(self):
        root = self.bundle.parent
        current = root / "current"
        current.unlink()
        source = self.install_source("0.9.48", "exit 0\n")
        alias = self.root / "linked-root"
        alias.symlink_to(root, target_is_directory=True)
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}):
            pid = os.fork()
            if pid == 0:
                with patch("update.recover_pending_install",
                           side_effect=lambda *_: os._exit(91) if current.is_symlink() else None):
                    Updater(source).install_local()
                os._exit(92)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 91)
        self.assertTrue((root / ".pending-install").exists())
        with update_lock(alias):
            self.assertEqual(current.resolve(), root / "0.9.48")
            self.assertTrue((current / "AppRun").is_file())
            self.assertFalse((root / ".pending-install").exists())

    def test_recovery_removes_read_only_workspace_without_masking_original_failure(self):
        root = self.bundle.parent
        with self.assertRaisesRegex(UpdateError, "Fixture-Installationsfehler"):
            with update_lock(root), install_workspace(root, ".install-") as work:
                nested = work / "app/nested"
                nested.mkdir(parents=True)
                (nested / "data").write_bytes(b"synthetic bundle")
                nested.chmod(0o555)
                raise UpdateError("Fixture-Installationsfehler")
        self.assertFalse(work.exists())
        self.assertFalse((root / ".pending-install").exists())

    def test_workspace_retry_keeps_marker_when_lstat_temporarily_fails(self):
        root = self.bundle.parent
        source = self.install_source("0.9.48", "exit 0\n")
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}), \
                patch("update.remove_install_tree", side_effect=OSError("Fixture-E/A-Fehler")):
            Updater(source).install_local()
        marker, = root.glob(".cleanup-*")
        work, = (path for path in root.glob(".install-*") if path.is_dir())
        original_lstat = pathlib.Path.lstat

        def lstat(path):
            if path == work:
                raise OSError("Fixture-E/A-Fehler")
            return original_lstat(path)

        with patch.object(pathlib.Path, "lstat", lstat):
            update.retry_workspace_cleanup(root)
        self.assertTrue(marker.exists())
        self.assertTrue(work.exists())
        update.retry_workspace_cleanup(root)
        self.assertFalse(marker.exists())
        self.assertFalse(work.exists())

    def test_workspace_io_error_does_not_report_committed_install_as_failed(self):
        source = self.install_source("0.9.48", "exit 0\n")
        (self.bundle / "AppRun").touch()
        current = self.bundle.parent / "current"
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}), \
                patch("update.remove_install_tree", side_effect=OSError("Fixture-E/A-Fehler")):
            result = Updater(source).install_local()
            self.assertTrue(result["installed"])
            self.assertTrue(Updater(current).rollback()["rolledBack"])
        self.assertEqual(current.resolve(), self.bundle)
        self.assertFalse((current.parent / ".pending-install").exists())
        self.assertEqual(len(list(current.parent.glob(".cleanup-*"))), 1)
        self.assertEqual(len(list(current.parent.glob(".install-*"))), 1)
        with update_lock(current.parent):
            self.assertFalse(list(current.parent.glob(".cleanup-*")))
            self.assertFalse(list(current.parent.glob(".install-*")))

    def test_activation_temp_cleanup_error_preserves_success(self):
        source = self.install_source("0.9.48", "exit 0\n")
        real_cleanup = tempfile.TemporaryDirectory.cleanup

        def cleanup(directory):
            real_cleanup(directory)
            if pathlib.Path(directory.name).name.startswith(".activation-"):
                raise OSError("Fixture-E/A-Fehler")

        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root)}), \
                patch.object(tempfile.TemporaryDirectory, "cleanup", new=cleanup):
            self.assertTrue(Updater(source).install_local()["installed"])
        self.assertEqual((self.bundle.parent / "current").resolve().name, "0.9.48")

    def tearDown(self):
        self.tmp.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
