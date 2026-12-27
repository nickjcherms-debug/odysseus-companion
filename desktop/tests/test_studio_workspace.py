"""The sealed workspace. The seal itself is attacked for real where ODIE_SEAL_TESTS=1 (Linux, root, bubblewrap)."""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from odie_desktop.studio import workspace as ws
from odie_desktop.studio.workspace import RunResult, SealUnavailable, Workspace, seal_args


def test_seal_args_name_our_distro_and_default_to_no_net():
    a = seal_args("p1", ["ls", "a b"])
    assert a[:6] == ["wsl.exe", "-d", "OdieStudio", "-u", "root", "--exec"]
    assert "--net" not in a and "--net" in seal_args("p1", ["ls"], net=True)
    assert json.loads(base64.b64decode(a[-1])) == ["ls", "a b"]  # nothing for a shell to reinterpret


@pytest.mark.parametrize("bad", ["../x", "a/b", "", "-u", "A b", ".", "x" * 65])
def test_project_ids_cannot_escape(bad):
    with pytest.raises(ValueError):
        seal_args(bad, ["ls"])


def test_run_refuses_when_the_probe_fails(monkeypatch):
    w = Workspace()
    monkeypatch.setattr(w, "_probe", lambda: False)
    monkeypatch.setattr(ws, "_popen", lambda *a, **k: pytest.fail("ran without a seal"))
    with pytest.raises(SealUnavailable):
        w.run("p1", ["ls"])


def test_output_keeps_the_end_and_reports_timeouts(monkeypatch):
    w = Workspace()
    monkeypatch.setattr(w, "_probe", lambda: True)
    monkeypatch.setattr(ws, "seal_args", lambda *a, **k: [sys.executable, "-c",
                        "import sys; print('x'*90000 + 'END'); sys.exit(124)"])
    r = w.run("p1", ["ls"])
    assert isinstance(r, RunResult) and r.timed_out and r.out.rstrip().endswith("END") and len(r.out) <= 20_000


def test_setup_stops_without_wsl(monkeypatch):
    monkeypatch.setattr(ws, "_wsl", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(ws, "install_wsl", lambda: ws.NO_WSL)
    with pytest.raises(SealUnavailable, match="wsl --install --no-distribution"):
        Workspace().setup(lambda m: None)


def test_setup_starts_windows_own_installer(monkeypatch):
    import types
    asked = []
    shell = types.SimpleNamespace(ShellExecuteW=lambda *a: asked.append(a) or answer)
    monkeypatch.setattr(ws, "_wsl", lambda *a, **k: (1, ""))
    monkeypatch.setattr(ws, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(ws, "ctypes", types.SimpleNamespace(windll=types.SimpleNamespace(shell32=shell)))
    for answer, says in ((42, "restart the PC"), (5, "as administrator")):  # 5: the owner said no
        with pytest.raises(SealUnavailable, match=says):
            Workspace().setup(lambda m: None)
    assert asked[0][1] == "runas" and asked[0][2].endswith("wsl.exe") and asked[0][3] == "--install --no-distribution"


def test_image_with_a_wrong_checksum_is_refused(monkeypatch, tmp_path):
    f = tmp_path / "img"
    f.write_bytes(b"tampered")
    with pytest.raises(SealUnavailable, match="checksum"):
        ws.check_image(f)
    assert not f.exists()


def test_existing_wsl_settings_are_left_alone(tmp_path):
    f = tmp_path / ".wslconfig"
    f.write_text("[wsl2]\nmemory=30GB\n")
    ws.limit_memory(f)
    assert "30GB" in f.read_text()
    f.unlink()
    ws.limit_memory(f)
    assert "memory=12GB" in f.read_text()


# ---- attacks on the real seal ------------------------------------------------------------
sealed = pytest.mark.skipif(not os.environ.get("ODIE_SEAL_TESTS"), reason="needs Linux, root and bubblewrap")


@pytest.fixture
def outside():
    """A folder everyone on the machine can read, so only the seal keeps a command out of it."""
    d = Path(tempfile.mkdtemp(prefix="odie-seal-", dir="/var/tmp"))
    d.chmod(0o755)
    yield d
    shutil.rmtree(d)


@pytest.fixture
def seal(outside):
    root = outside / "projects"
    root.mkdir()

    def run(cmd, net=False, seconds=20, project="p1", env=None, stdin=b""):
        args = [sys.executable, str(ws.GUEST), "--project", project, "--seconds", str(seconds)]
        args += (["--net"] if net else []) + ["--cmd", base64.b64encode(json.dumps(cmd).encode()).decode()]
        return subprocess.run(args, input=stdin, capture_output=True, timeout=60,
                              env={**os.environ, "ODIE_SEAL_ROOT": str(root), "ODIE_SEAL_NO_SCOPE": "1", **(env or {})})
    run.root = root
    assert run(["echo", "alive"]).stdout == b"alive\n"  # so a refusal below is the seal, not a broken setup
    return run


@sealed
def test_files_and_keys_outside_are_invisible(seal, outside):
    secret = outside / "secret"
    secret.write_text("TOPSECRET")
    secret.chmod(0o644)
    assert seal(["cat", str(secret)]).returncode != 0
    out = seal(["sh", "-c", "env; ls /mnt /run /root /home /srv /init 2>&1; cat /proc/1/environ /proc/*/environ"],
               env={"API_KEY": "TOPSECRET"})
    assert b"TOPSECRET" not in out.stdout + out.stderr and b"HOME=/work/.home" in out.stdout


@sealed
def test_one_project_cannot_see_or_change_another(seal):
    assert seal(["sh", "-c", "echo mine > /work/a"], project="p1").returncode == 0
    r = seal(["sh", "-c", f"ls /work; cat {seal.root}/p1/a"], project="p2")
    assert b"mine" not in r.stdout and b"a\n" not in r.stdout


@sealed
def test_link_out_of_the_project_leads_nowhere(seal, outside):
    (outside / "secret").write_text("TOPSECRET")
    r = seal(["sh", "-c", f"ln -s {outside}/secret /work/l; cat /work/l"])
    assert r.returncode != 0 and b"TOPSECRET" not in r.stdout


@sealed
def test_no_network_at_all_by_default(seal):
    probe = "import socket,sys\n" \
            "names=[n for _,n in socket.if_nameindex()]\nprint(names)\n" \
            "try:\n socket.create_connection(('1.1.1.1',53),2); sys.exit(0)\nexcept OSError: sys.exit(7)"
    r = seal(["python3", "-c", probe])
    assert r.returncode == 7 and r.stdout.strip() == b"['lo']"


@sealed
def test_system_is_read_only_and_not_root(seal):
    assert seal(["sh", "-c", "echo x > /usr/bin/evil"]).returncode != 0
    assert seal(["id", "-u"]).stdout.strip() != b"0"


@sealed
def test_time_limit_kills_children_too(seal):
    t = time.time()
    r = seal(["sh", "-c", "(sleep 77 &) ; trap '' TERM; sleep 77"], seconds=1)
    assert r.returncode in (124, 137) and time.time() - t < 15
    left = [p for p in os.listdir("/proc") if p.isdigit() and _cmd(p) == b"sleep\x0077\x00"]
    assert not left


def _cmd(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read()
    except OSError:
        return b""


@sealed
def test_work_folder_stdin_and_exit_codes_pass_through(seal):
    assert seal(["sh", "-c", "cat > /work/a && cat /work/a"], stdin=b"ok\n").stdout == b"ok\n"
    assert seal(["sh", "-c", "exit 3"]).returncode == 3
    assert seal(["ls"], project="../p").returncode != 0


@sealed
def test_delete_does_not_follow_links(seal, outside):
    keep = outside / "keep"
    keep.mkdir()
    (keep / "f").write_text("x")
    seal(["true"])
    os.symlink(keep, seal.root / "p1" / "l")
    subprocess.run([sys.executable, str(ws.GUEST), "--project", "p1", "--delete"], check=True,
                   env={**os.environ, "ODIE_SEAL_ROOT": str(seal.root)})
    assert not (seal.root / "p1").exists() and (keep / "f").exists()
