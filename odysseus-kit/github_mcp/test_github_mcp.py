"""Tests for the Odysseus GitHub connector, using a local git "GitHub" and a fake API.

Run:  python -m pytest -q odysseus-kit/github_mcp
"""
import base64
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import odysseus_github_mcp as g  # noqa: E402


def sh(*a, cwd=None):
    return subprocess.run(a, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    # A bare repo standing in for github.com/me/app.
    remotes = tmp_path / "remotes"
    bare = remotes / "me" / "app.git"
    bare.parent.mkdir(parents=True)
    sh("git", "init", "-q", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "seed"
    sh("git", "clone", "-q", str(bare), str(seed))
    sh("git", "checkout", "-q", "-b", "main", cwd=seed)
    (seed / "README.md").write_text("hello\n")
    sh("git", "add", "-A", cwd=seed)
    sh("git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "init", cwd=seed)
    sh("git", "push", "-q", "origin", "main", cwd=seed)

    monkeypatch.setenv("ODIE_GITHUB_WORKDIR", str(tmp_path / "work"))
    monkeypatch.setenv("ODIE_GITHUB_REPOS", "me/*")
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.method, request.url.path, request.content))
        assert request.headers["authorization"] == "Bearer tok123"
        p = request.url.path
        if p == "/user":
            return httpx.Response(200, json={"login": "me", "id": 7})
        if p == "/repos/me/app":
            return httpx.Response(200, json={"default_branch": "main", "full_name": "me/app"})
        if p == "/repos/me/app/pulls" and request.method == "GET":
            return httpx.Response(200, json=[])
        if p == "/repos/me/app/pulls" and request.method == "POST":
            body = json.loads(request.content)
            return httpx.Response(201, json={"number": 5, "html_url": "https://x/pull/5", **body})
        if p == "/repos/me/app/pulls/5":
            return httpx.Response(200, json={"number": 5, "html_url": "https://x/pull/5", "state": "open",
                                             "head": {"sha": "abc1234def"}, "mergeable": True})
        if p == "/repos/me/app/commits/abc1234def/check-runs":
            return httpx.Response(200, json={"check_runs": [
                {"name": "test", "status": "completed", "conclusion": "failure"}]})
        if p == "/repos/me/app/actions/runs":
            return httpx.Response(200, json={"workflow_runs": [{"id": 9, "name": "CI", "conclusion": "failure"}]})
        if p == "/repos/me/app/actions/runs/9/jobs":
            return httpx.Response(200, json={"jobs": [{"id": 11, "name": "test", "conclusion": "failure",
                                                       "steps": [{"name": "pytest", "conclusion": "failure"}]}]})
        if p == "/repos/me/app/actions/jobs/11/logs":
            return httpx.Response(200, text="line\n" * 5 + "AssertionError: boom", headers={"content-type": "text/plain"})
        if p.startswith("/repos/me/app/contents/"):
            return httpx.Response(200, json={"type": "file", "sha": "s",
                                             "content": base64.b64encode(b"hello\n").decode()})
        return httpx.Response(404, json={"message": "Not Found"})

    gh = g.GitHub(token="tok123", api="https://api.test", git_base=remotes.as_uri(),
                  transport=httpx.MockTransport(handler))
    return {"gh": gh, "bare": bare, "calls": calls}


def test_branch_rules():
    assert g.work_branch("fix-x", "main") == "odysseus/fix-x"
    assert g.work_branch("odysseus/fix-x", "main") == "odysseus/fix-x"
    for bad in ("main", "odysseus/main", "master", "", "a..b", "refs/heads/main", "x y"):
        with pytest.raises(g.GitHubToolError):
            g.work_branch(bad, "main")
    with pytest.raises(g.GitHubToolError):
        g.work_branch("trunk-2", "trunk-2")  # the repo's own default branch name


def test_allow_list(monkeypatch):
    monkeypatch.setenv("ODIE_GITHUB_REPOS", "me/*,other/one")
    assert g.check_repo("me/app") == "me/app"
    assert g.check_repo("https://github.com/other/one.git") == "other/one"
    for bad in ("other/two", "stranger/app", "nope", "../etc"):
        with pytest.raises(g.GitHubToolError):
            g.check_repo(bad)


def test_full_flow(env):
    gh, bare = env["gh"], env["bare"]
    c = g.tool_clone(gh, "me/app")
    path = Path(c["path"])
    assert (path / "README.md").read_text() == "hello\n"
    # The copy can't push by itself and stores no credentials or token.
    assert "PUSH-DISABLED" in sh("git", "config", "remote.origin.pushurl", cwd=path)
    assert "tok123" not in (path / ".git" / "config").read_text()
    with pytest.raises(subprocess.CalledProcessError):
        sh("git", "push", "origin", "HEAD:refs/heads/main", cwd=path)

    (path / "README.md").write_text("hello world\n")
    with pytest.raises(g.GitHubToolError):
        g.tool_push_branch(gh, str(path), "main", "try main")
    r = g.tool_push_branch(gh, str(path), "better-readme", "Improve README")
    assert r["branch"] == "odysseus/better-readme"
    assert sh("git", "--git-dir", str(bare), "log", "-1", "--format=%s", "odysseus/better-readme") == "Improve README"
    # main untouched
    assert sh("git", "--git-dir", str(bare), "log", "-1", "--format=%s", "main") == "init"
    author = sh("git", "--git-dir", str(bare), "log", "-1", "--format=%an <%ae>", "odysseus/better-readme")
    assert author == "Odysseus (for me) <7+me@users.noreply.github.com>"

    with pytest.raises(g.GitHubToolError):  # nothing new to push
        g.tool_push_branch(gh, "/tmp", "x", "m")

    pr = g.tool_open_pr(gh, "me/app", "better-readme", "Improve README", "Why: clearer.")
    assert pr["number"] == 5 and pr["base"] == "main" and pr["head"] == "odysseus/better-readme"
    sent = json.loads([c for c in env["calls"] if c[0] == "POST"][-1][2])
    assert sent["base"] == "main" and "Opened by Odysseus" in sent["body"]

    st = g.tool_pr_status(gh, "me/app", 5)
    assert st["summary"] == "some checks failed"
    logs = g.tool_failed_logs(gh, "me/app", 5)
    assert logs[0]["failed_steps"] == ["pytest"] and "AssertionError" in logs[0]["log_tail"]

    # Refresh keeps local work and reports it.
    (path / "new.txt").write_text("x")
    again = g.tool_clone(gh, "me/app")
    assert "uncommitted" in again["note"]


def test_path_outside_workdir_refused(env, tmp_path):
    with pytest.raises(g.GitHubToolError):
        g.checkout_path(str(tmp_path))


def test_read_file(env):
    r = g.tool_read(env["gh"], "me/app", "README.md")
    assert r["content"] == "hello\n"


def test_server_lists_tools(env):
    mcp = g.build_server(env["gh"])
    import asyncio
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"github_clone", "github_push_branch", "github_open_pull_request", "github_failed_logs"} <= names
    assert not any("merge" in n for n in names)
