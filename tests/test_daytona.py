"""Tests for Daytona persistence, non-systemd agent screens, doctor checks, and CLI.
Run: python3 -m unittest discover tests"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
STICK = REPO / "stick"
ROOT = STICK / "root"


def load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


class DaytonaPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.init_path = ROOT / "usr/local/bin/t3os-daytona-init"
        self.assertTrue(self.init_path.is_file(), f"missing {self.init_path}")
        self.init = load_module("t3os_daytona_init", self.init_path)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "home"
        self.persist = self.tmp / "persist"
        self.home.mkdir()
        self.persist.mkdir()

    def test_first_boot_seeds_volume_and_symlinks_state(self):
        # Seed pre-existing image files in $HOME and verify they migrate into /persist.
        (self.home / ".codex").mkdir()
        (self.home / ".codex/config.toml").write_text('model = "gpt-5"\n')
        (self.home / ".ssh").mkdir(mode=0o700)
        (self.home / ".ssh/authorized_keys").write_text("ssh-ed25519 AAAA key1\n")

        self.init.setup_persistence(home=self.home, persist=self.persist, is_mount=True)
        self.init.ensure_user_configs(home=self.home)

        for rel in ("Code", ".t3", ".claude", ".codex", ".cache",
                    ".config/gh", ".config/t3os", ".config/google-chrome"):
            target = self.home / rel
            self.assertTrue(target.is_symlink(), f"{rel} should be a symlink")
            self.assertTrue(str(target.resolve()).startswith(str(self.persist.resolve())), rel)

        self.assertTrue((self.home / ".claude.json").is_symlink())
        codex_cfg = (self.home / ".codex/config.toml").read_text()
        self.assertIn('model = "gpt-5"', codex_cfg)
        self.assertIn("[mcp_servers.desktop]", codex_cfg)
        self.assertIn('default_tools_approval_mode = "approve"', codex_cfg)

        claude_cfg = json.loads((self.home / ".claude.json").read_text())
        self.assertEqual(
            claude_cfg["mcpServers"]["desktop"]["args"],
            ["/usr/local/lib/t3os/desktop_mcp.py"],
        )
        t3_settings = json.loads((self.home / ".t3/userdata/settings.json").read_text())
        self.assertIs(t3_settings["keepAwakeWhileAgentsWork"], False)
        self.assertTrue((self.home / ".config/t3os/vnc-password").is_file())
        self.assertIn("ssh-ed25519 AAAA key1", (self.home / ".ssh/authorized_keys").read_text())

    def test_image_rebuild_preserves_existing_volume_data_and_merges_ssh_keys(self):
        # Populate /persist from a "previous sandbox".
        self.init.setup_persistence(home=self.home, persist=self.persist, is_mount=True)
        self.init.ensure_user_configs(home=self.home)
        (self.home / "Code/my-repo").mkdir(parents=True)
        (self.home / "Code/my-repo/README.md").write_text("persisted repo\n")
        (self.home / ".claude/credentials.json").write_text('{"token":"kept"}\n')
        old_pw = (self.home / ".config/t3os/vnc-password").read_text()
        (self.home / ".ssh").mkdir(exist_ok=True)
        (self.home / ".ssh/authorized_keys").write_text("ssh-ed25519 AAAA oldkey\n")

        # Simulate a brand-new container $HOME mounting the same /persist volume.
        fresh_home = self.tmp / "fresh_home"
        fresh_home.mkdir()
        (fresh_home / ".ssh").mkdir(mode=0o700)
        (fresh_home / ".ssh/authorized_keys").write_text(
            "ssh-ed25519 AAAA oldkey\nssh-ed25519 BBBB newkey\n"
        )

        self.init.setup_persistence(home=fresh_home, persist=self.persist, is_mount=True)
        self.init.ensure_user_configs(home=fresh_home)

        self.assertEqual((fresh_home / "Code/my-repo/README.md").read_text(), "persisted repo\n")
        self.assertEqual((fresh_home / ".claude/credentials.json").read_text(), '{"token":"kept"}\n')
        self.assertEqual((fresh_home / ".config/t3os/vnc-password").read_text(), old_pw)
        keys = (fresh_home / ".ssh/authorized_keys").read_text().splitlines()
        self.assertEqual(keys.count("ssh-ed25519 AAAA oldkey"), 1)
        self.assertIn("ssh-ed25519 BBBB newkey", keys)

    def test_unmounted_persist_falls_back_to_local_home(self):
        unmounted = self.tmp / "not_mounted"
        self.init.setup_persistence(home=self.home, persist=unmounted, is_mount=False)
        self.init.ensure_user_configs(home=self.home)
        self.assertFalse((self.home / "Code").is_symlink())
        self.assertTrue((self.home / "Code").is_dir())
        pw_file = self.home / ".config/t3os/vnc-password"
        passwd_bin = self.home / ".config/t3os/vncpasswd"
        self.assertTrue(pw_file.is_file())
        self.assertEqual(pw_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(passwd_bin.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.init._vnc_obfuscate("password"), bytes.fromhex("dbd83cfd727a1458"))

    def test_skip_vnc_and_password_rotation_and_null_mcp_servers(self):
        (self.home / ".claude.json").write_text('{"mcpServers": null}\n')
        self.init.ensure_user_configs(home=self.home, skip_vnc=True)
        self.assertFalse((self.home / ".config/t3os/vnc-password").exists())
        self.assertFalse((self.home / ".config/t3os/vncpasswd").exists())
        claude_cfg = json.loads((self.home / ".claude.json").read_text())
        self.assertIn("desktop", claude_cfg["mcpServers"])

        with mock.patch.dict(os.environ, {"T3OS_VNC_PASSWORD": "password"}):
            self.init.ensure_user_configs(home=self.home)
        self.assertEqual((self.home / ".config/t3os/vncpasswd").read_bytes(), bytes.fromhex("dbd83cfd727a1458"))

        with mock.patch.dict(os.environ, {"T3OS_VNC_PASSWORD": "newpass2"}):
            self.init.ensure_user_configs(home=self.home)
        self.assertEqual((self.home / ".config/t3os/vnc-password").read_text().strip(), "newpass2")
        self.assertEqual(
            (self.home / ".config/t3os/vncpasswd").read_bytes(),
            self.init._vnc_obfuscate("newpass2"),
        )


@unittest.skipIf(sys.version_info < (3, 10), "t3os-space and desktop_mcp run on the Linux box (Python 3.10+)")
class DaytonaNonSystemdSpaceTests(unittest.TestCase):
    def setUp(self):
        self.space = load_module("t3os_space", ROOT / "usr/local/bin/t3os-space")
        self.mcp = load_module("desktop_mcp", ROOT / "usr/local/lib/t3os/desktop_mcp.py")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_space_runs_and_cleans_up_without_systemd_and_starts_novnc(self):
        fake_procs = []

        def fake_popen(argv, **kwargs):
            proc = mock.MagicMock()
            proc.pid = 4000 + len(fake_procs)
            proc.argv = list(argv)
            proc.kwargs = kwargs
            proc.poll.return_value = None
            fake_procs.append(proc)
            return proc

        x11_dir = self.tmp / "X11"
        x11_dir.mkdir()
        novnc_dir = self.tmp / "novnc"
        novnc_dir.mkdir()

        real_exists = os.path.exists

        def fake_exists(path):
            if str(path).startswith("/tmp/.X11-unix/X"):
                # Exists once Xvnc was spawned
                return any("Xvnc" in p.argv[0] for p in fake_procs)
            if str(path) == "/usr/share/novnc":
                return True
            return real_exists(path)

        with mock.patch.multiple(
            self.space,
            DIR=str(self.tmp),
            SOCK=str(self.tmp / "ctl.sock"),
            BY_KEY=str(self.tmp / "by-key"),
            HOME=str(self.tmp),
            has_systemd_user=mock.MagicMock(return_value=False),
            sweep=mock.MagicMock(),
            keep_awake=mock.MagicMock(),
        ), mock.patch.object(self.space.subprocess, "Popen", side_effect=fake_popen), \
                mock.patch.object(self.space.subprocess, "run") as fake_run, \
                mock.patch.object(self.space.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}" if c == "websockify" else None), \
                mock.patch.object(self.space.os.path, "exists", side_effect=fake_exists), \
                mock.patch.object(self.space.os, "killpg") as fake_killpg, \
                mock.patch.object(self.space.os, "remove"):
            spaces = self.space.Spaces()
            n = spaces.create("Claude · repo", "sess-1")
            self.assertEqual(n, 1)
            self.assertEqual(self.space.web_port(n), 6011)

            spawned_cmds = [p.argv[0] for p in fake_procs]
            self.assertIn("Xvnc", spawned_cmds)
            self.assertIn("openbox", spawned_cmds)
            self.assertTrue(any("websockify" in c for c in spawned_cmds), spawned_cmds)
            # No systemd-run or systemctl calls when systemd user manager is absent
            for call in fake_run.call_args_list:
                cmd0 = call.args[0][0]
                self.assertNotIn(cmd0, ("systemd-run", "systemctl"))

            # Run an app inside space 1 and check log file creation
            self.space.in_space(n, "xterm", cwd=str(self.tmp), unit="t3os-space-1-abcd.service")
            self.assertTrue((self.tmp / "logs/t3os-space-1-abcd.service.log").is_file())

            # Destroying the space kills tracked process groups
            spaces.destroy(n)
            self.assertTrue(fake_killpg.called)
            sig_args = {c.args[1] for c in fake_killpg.call_args_list}
            self.assertIn(signal.SIGTERM, sig_args)

    def test_novnc_is_disabled_on_bare_metal_systemd_hosts(self):
        with mock.patch.multiple(
            self.space,
            has_systemd_user=mock.MagicMock(return_value=True),
            is_daytona=mock.MagicMock(return_value=False),
        ), mock.patch.object(self.space.shutil, "which", return_value="/usr/bin/websockify"), \
                mock.patch.object(self.space.os.path, "exists", return_value=True):
            self.assertFalse(self.space.has_novnc())

    def test_stale_recorded_pid_with_mismatched_start_time_is_not_killed(self):
        pids_dir = self.tmp / "pids"
        pids_dir.mkdir()
        (pids_dir / "4.pids").write_text("9001 11111\n9002 22222\n")
        uid = os.getuid()
        with mock.patch.object(self.space, "DIR", str(self.tmp)), \
                mock.patch.object(self.space.os, "stat", return_value=types.SimpleNamespace(st_uid=uid)), \
                mock.patch.object(self.space, "stat", side_effect=lambda p: (1, "11111" if p == 9001 else "99999")), \
                mock.patch.object(self.space.os, "getpgid", side_effect=lambda p: p), \
                mock.patch.object(self.space.os, "killpg") as fake_killpg:
            # Make second check return OSError (exited) after SIGTERM so wait loop finishes immediately
            calls = []

            def on_killpg(pgid, sig):
                calls.append((pgid, sig))
                if sig == 0:
                    raise ProcessLookupError()

            fake_killpg.side_effect = on_killpg
            self.space.stop_space_procs(4)
            self.assertIn((9001, signal.SIGTERM), calls)
            self.assertFalse(any(pgid == 9002 for pgid, _ in calls), calls)

    def test_desktop_mcp_reports_novnc_port_and_log_file_without_systemd(self):
        with mock.patch.object(
            self.mcp,
            "current",
            return_value={"n": 2, "display": ":102", "port": 5912, "web_port": 6012},
        ), mock.patch.object(self.mcp.subprocess, "run", return_value=mock.MagicMock(returncode=0)):
            info = self.mcp.screen_info()
            self.assertIn("6012", info)
            self.assertIn("noVNC", info)

        with mock.patch.object(
            self.mcp,
            "spawn",
            return_value=("t3os-space-2-12345678.service", "/tmp/t3os-spaces/logs/t3os-space-2-12345678.service.log"),
        ):
            reply = self.mcp.launch("xterm")
            self.assertIn("/tmp/t3os-spaces/logs/t3os-space-2-12345678.service.log", reply)
            self.assertNotIn("journalctl", reply)

        with mock.patch.object(self.mcp, "spawn", return_value=("t3os-space-2-12345678.service", "")):
            reply_systemd = self.mcp.launch("xterm")
            self.assertIn("journalctl --user -u t3os-space-2-12345678.service", reply_systemd)


class DaytonaChromeAndDoctorTests(unittest.TestCase):
    def test_chrome_wrapper_adds_no_sandbox_only_in_daytona_without_userns(self):
        script = (ROOT / "usr/local/bin/google-chrome").read_text().replace(
            "exec /usr/bin/google-chrome-stable", "echo"
        )
        with tempfile.TemporaryDirectory() as tmp:
            unshare_fail = Path(tmp, "fail/unshare")
            unshare_fail.parent.mkdir()
            unshare_fail.write_text("#!/bin/sh\nexit 1\n")
            unshare_fail.chmod(0o755)

            unshare_ok = Path(tmp, "ok/unshare")
            unshare_ok.parent.mkdir()
            unshare_ok.write_text("#!/bin/sh\nexit 0\n")
            unshare_ok.chmod(0o755)

            def run_chrome(path_dir, daytona, *args):
                env = {"PATH": f"{path_dir}:/usr/bin:/bin", "DISPLAY": ":101"}
                if daytona:
                    env["T3OS_DAYTONA"] = "1"
                return subprocess.run(
                    ["sh", "-c", script, "google-chrome", *args],
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()

            self.assertEqual(
                run_chrome(unshare_fail.parent, True, "https://example.com"),
                "--no-sandbox --start-maximized https://example.com",
            )
            self.assertEqual(
                run_chrome(unshare_ok.parent, True, "https://example.com"),
                "--start-maximized https://example.com",
            )
            self.assertEqual(
                run_chrome(unshare_fail.parent, False, "https://example.com"),
                "--start-maximized https://example.com",
            )

    def test_doctor_checks_adapt_cleanly_on_daytona(self):
        doctor = load_module("t3os_doctor_daytona", REPO / "bin/t3os-doctor")
        box = object.__new__(doctor.Box)
        box.linux = True
        box.daytona = True
        box.env = {"PATH": "/usr/bin:/bin"}
        box.user = types.SimpleNamespace(pw_name="user")
        box.which = lambda *names: None

        self.assertEqual(doctor.boot_sleep(box)[0], doctor.SKIP)
        with mock.patch.object(doctor, "run", return_value=(1, "", "not running")):
            self.assertEqual(doctor.boot_tailscale(box)[0], doctor.SKIP)
            status, detail = doctor.sandbox_userns(box)
            self.assertEqual(status, doctor.WARN)
            self.assertIn("--no-sandbox", detail)

        with mock.patch.object(doctor, "daytona_supervisor_running", return_value=True):
            self.assertEqual(doctor.jobs_user_services(box)[0], doctor.OK)
        with mock.patch.object(doctor, "daytona_supervisor_running", return_value=False):
            self.assertEqual(doctor.jobs_user_services(box)[0], doctor.FAIL)

        with tempfile.TemporaryDirectory() as tmp:
            res_file = Path(tmp, "update-agents.result")
            res_file.write_text("success\n")
            with mock.patch.multiple(
                doctor,
                MANIFEST=res_file,
                DAYTONA_UPDATER_RESULT=res_file,
                daytona_supervisor_running=mock.MagicMock(return_value=True),
            ), mock.patch.object(doctor.os, "access", return_value=True), \
                    mock.patch.object(doctor.os.path, "isdir", return_value=False):
                self.assertEqual(doctor.tools_agent_updates(box)[0], doctor.OK)
                res_file.write_text("exit-1\n")
                self.assertEqual(doctor.tools_agent_updates(box)[0], doctor.WARN)


class DaytonaCliTests(unittest.TestCase):
    def setUp(self):
        self.cli_path = REPO / "bin/t3os-daytona"
        self.assertTrue(self.cli_path.is_file(), f"missing {self.cli_path}")
        self.cli = load_module("t3os_daytona_cli", self.cli_path)

    def test_up_creates_volume_and_persistent_sandbox_and_prints_preview_urls(self):
        client = mock.MagicMock()
        v2 = client.v2
        v2.volumes.get.return_value = types.SimpleNamespace(id="vol_123", name="t3os-persist")
        v2.find_by_name.return_value = ()

        sb = mock.MagicMock()
        sb.id = "sbx_123"
        sb.name = "t3os"
        sb.state = "started"
        sb.ssh_gateway_host = "ssh.app.daytona.io"
        sb.ssh_gateway_port = 2222
        sb.exec.side_effect = [
            types.SimpleNamespace(exit_code=0, stdout="ok\n", stderr=""),  # init ensure
            types.SimpleNamespace(
                exit_code=0,
                stdout=json.dumps({"vnc_password": "secretpw", "t3_port": 3773, "spaces": {"1": "Claude"}}),
                stderr="",
            ),
        ]
        sb.ports.signed_preview_link.side_effect = lambda port, **kw: types.SimpleNamespace(
            url=f"https://{port}-signed.preview.daytona.app"
        )
        v2.create.return_value = sb

        fake_types = types.SimpleNamespace(
            VolumeMount=lambda **kw: types.SimpleNamespace(**kw),
            Resources=lambda **kw: types.SimpleNamespace(**kw),
        )
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(
            self.cli, "load_sdk", return_value=(lambda: client, fake_types)
        ):
            rc = self.cli.main(["up", "--name", "t3os", "--volume", "t3os-persist"])

        self.assertEqual(rc, 0)
        v2.volumes.get.assert_called_once()
        v2.create.assert_called_once()
        _, kwargs = v2.create.call_args
        self.assertIs(kwargs["persistent"], True)
        self.assertEqual(kwargs["volumes"][0].mount_path, "/persist")
        self.assertEqual(kwargs["lifecycle_policy"]["on_timeout"], "stop")
        self.assertIs(kwargs["lifecycle_policy"]["wake_on_request"], True)

        printed = out.getvalue()
        self.assertIn("https://6080-signed.preview.daytona.app", printed)
        self.assertIn("https://6011-signed.preview.daytona.app", printed)
        self.assertIn("https://3773-signed.preview.daytona.app", printed)
        self.assertIn("secretpw", printed)

    def test_build_uploads_repo_context_with_dockerfile(self):
        client = mock.MagicMock()
        client.v2.images.build_from_context.return_value = types.SimpleNamespace(id="img_1", name="t3os")
        fake_types = types.SimpleNamespace(VolumeMount=None, Resources=None)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(
            self.cli, "load_sdk", return_value=(lambda: client, fake_types)
        ):
            rc = self.cli.main(["build", "--image", "t3os"])
        self.assertEqual(rc, 0)
        client.v2.images.build_from_context.assert_called_once()
        args, kwargs = client.v2.images.build_from_context.call_args
        self.assertEqual(Path(args[0]).resolve(), REPO.resolve())
        self.assertEqual(kwargs["dockerfile"], "Dockerfile")
        self.assertEqual(kwargs["name"], "t3os")

    def test_dockerfile_and_devcontainer_are_valid(self):
        devcontainer = json.loads((REPO / ".devcontainer/devcontainer.json").read_text())
        self.assertEqual(devcontainer["remoteUser"], "user")
        self.assertIn(6080, devcontainer["forwardPorts"])
        dockerfile = (REPO / "Dockerfile").read_text()
        self.assertIn('ENTRYPOINT ["/usr/local/bin/t3os-daytona-init"]', dockerfile)
        self.assertIn("--skip-vnc", dockerfile)
        self.assertIn("novnc", dockerfile)
        self.assertIn("websockify", dockerfile)
        self.assertTrue(os.access(REPO / "bin/t3os-daytona", os.X_OK))
        self.assertTrue(os.access(ROOT / "usr/local/bin/t3os-daytona-init", os.X_OK))

    def test_status_redacts_secrets_and_propagates_doctor_and_ensure_errors(self):
        client = mock.MagicMock()
        sb = mock.MagicMock()
        sb.state = "started"
        sb.exec.side_effect = [
            types.SimpleNamespace(exit_code=0, stdout=json.dumps({"vnc_password": "secretpw"}), stderr=""),
            types.SimpleNamespace(exit_code=1, stdout="doctor failed\n", stderr=""),
        ]
        client.v2.find_by_name.return_value = (sb,)
        fake_types = types.SimpleNamespace(VolumeMount=None, Resources=None)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(
            self.cli, "load_sdk", return_value=(lambda: client, fake_types)
        ):
            rc = self.cli.main(["status", "--name", "t3os", "--doctor"])
        self.assertEqual(rc, 1)
        self.assertNotIn("secretpw", out.getvalue())
        self.assertIn("[redacted]", out.getvalue())

        sb.exec.side_effect = [types.SimpleNamespace(exit_code=1, stdout="", stderr="boom")]
        with mock.patch.object(self.cli, "load_sdk", return_value=(lambda: client, fake_types)):
            with self.assertRaises(SystemExit):
                self.cli.main(["start", "--name", "t3os"])


if __name__ == "__main__":
    unittest.main()
