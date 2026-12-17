"""GitHub connector for Odysseus (an MCP server, run over stdio).

Lets Odysseus read your repos, work on a local copy, and propose changes as
pull requests, the way Claude Code works. It is built so that nothing reaches
your main branch without you:

* Changes are only ever pushed to branches named ``odysseus/<name>``. Pushing to
  a repo's default branch (or main/master) is refused, and force-pushes are
  never used. There is no merge tool: you merge pull requests yourself.
* Only repos you list in ODIE_GITHUB_REPOS are touched (``owner/repo`` or
  ``owner/*``). With a fine-grained token, GitHub enforces its own repo list too.
* The token lives only in this process's environment. Local copies are cloned
  without it, their push URL is disabled, and the credential helper is turned
  off in each copy, so the agent's own shell can't push around these rules.

Settings (environment variables):
  GITHUB_TOKEN          fine-grained personal access token (required)
  ODIE_GITHUB_REPOS     comma-separated allow list, e.g. "nickjcherms-debug/*"
  ODIE_GITHUB_WORKDIR   where local copies go (default: ~/odysseus-github)
  ODIE_GITHUB_API       API base (default https://api.github.com; for tests)
  ODIE_GITHUB_GIT_BASE  git base URL (default https://github.com; for tests)
"""
from __future__ import annotations

import base64
import fnmatch
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

import httpx

BRANCH_PREFIX = "odysseus/"
PROTECTED_NAMES = {"main", "master", "trunk", "develop", "dev", "release", "production", "gh-pages"}
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
MAX_FILE = 120_000
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class GitHubToolError(Exception):
    """Shown to the model as the tool's error text."""


# ---------------------------------------------------------------------- policy
def allowed_patterns() -> list[str]:
    raw = os.environ.get("ODIE_GITHUB_REPOS", "")
    return [p.strip().lower() for p in raw.split(",") if p.strip()]


def check_repo(repo: str) -> str:
    repo = (repo or "").strip().strip("/")
    if repo.lower().startswith("https://github.com/"):
        repo = repo[len("https://github.com/"):].removesuffix(".git").strip("/")
    if not REPO_RE.match(repo):
        raise GitHubToolError(f"'{repo}' isn't a repo name. Use owner/name, e.g. octocat/hello-world.")
    patterns = allowed_patterns()
    if patterns and not any(fnmatch.fnmatch(repo.lower(), p) for p in patterns):
        raise GitHubToolError(
            f"{repo} isn't on this connector's allow list ({', '.join(patterns)}). "
            "Ask the user to add it to ODIE_GITHUB_REPOS.")
    return repo


def work_branch(name: str, default_branch: str) -> str:
    """Normalise a requested branch to odysseus/<name> and refuse protected ones."""
    name = (name or "").strip().strip("/")
    if name.lower().startswith("refs/heads/"):
        name = name[len("refs/heads/"):]
    if not name.startswith(BRANCH_PREFIX):
        name = BRANCH_PREFIX + name
    short = name[len(BRANCH_PREFIX):]
    if (not short or not BRANCH_RE.match(name) or ".." in name or name.endswith(".lock")
            or "//" in name or name.endswith("/")):
        raise GitHubToolError("Pick a simple branch name such as 'fix-login-bug'.")
    protected = {default_branch.lower(), *PROTECTED_NAMES}
    if name.lower() in protected or short.lower() in protected:
        raise GitHubToolError("Changes go to a new odysseus/... branch, never to a main branch.")
    return name


def workdir() -> Path:
    d = Path(os.environ.get("ODIE_GITHUB_WORKDIR") or Path.home() / "odysseus-github").expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


def checkout_path(path: str) -> Path:
    p = Path(path).expanduser().resolve()
    root = workdir()
    if p != root and root not in p.parents:
        raise GitHubToolError(f"That folder isn't one of this connector's copies (they live in {root}).")
    if not (p / ".git").exists():
        raise GitHubToolError("That folder isn't a copy made by github_clone.")
    return p


# ---------------------------------------------------------------------- GitHub
class GitHub:
    def __init__(self, token: Optional[str] = None, api: Optional[str] = None,
                 git_base: Optional[str] = None, transport: Optional[httpx.BaseTransport] = None):
        self.token = token if token is not None else os.environ.get("GITHUB_TOKEN", "")
        self.api = (api or os.environ.get("ODIE_GITHUB_API") or "https://api.github.com").rstrip("/")
        self.git_base = (git_base or os.environ.get("ODIE_GITHUB_GIT_BASE") or "https://github.com").rstrip("/")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "odysseus-github-mcp"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.http = httpx.Client(base_url=self.api, headers=headers, timeout=30,
                                 follow_redirects=True, transport=transport)
        self._me: Optional[dict] = None

    def need_token(self):
        if not self.token:
            raise GitHubToolError("GITHUB_TOKEN isn't set for the GitHub connector.")

    def req(self, method: str, path: str, **kw) -> Any:
        self.need_token()
        r = self.http.request(method, path, **kw)
        if r.status_code >= 400:
            try:
                msg = r.json().get("message", "")
            except ValueError:
                msg = r.text[:200]
            hint = {401: " (the token is wrong or expired)",
                    403: " (the token lacks permission for this, or a rate limit was hit)",
                    404: " (not found, or the token can't see it)"}.get(r.status_code, "")
            raise GitHubToolError(f"GitHub said {r.status_code}: {msg}{hint}")
        if r.status_code == 204 or not r.content:
            return None
        ctype = r.headers.get("content-type", "")
        return r.json() if "json" in ctype else r.text

    def me(self) -> dict:
        if self._me is None:
            self._me = self.req("GET", "/user")
        return self._me

    def repo_info(self, repo: str) -> dict:
        return self.req("GET", f"/repos/{repo}")

    # -- git with the token passed through the environment, never the command line
    def git_env(self) -> dict:
        env = dict(os.environ)
        env.pop("GITHUB_TOKEN", None)
        env["GIT_TERMINAL_PROMPT"] = "0"
        if self.token:
            basic = base64.b64encode(f"x-access-token:{self.token}".encode()).decode()
            n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
            env["GIT_CONFIG_COUNT"] = str(n + 2)
            env[f"GIT_CONFIG_KEY_{n}"] = f"http.{self.git_base}/.extraheader"
            env[f"GIT_CONFIG_VALUE_{n}"] = f"AUTHORIZATION: basic {basic}"
            env[f"GIT_CONFIG_KEY_{n + 1}"] = "credential.helper"
            env[f"GIT_CONFIG_VALUE_{n + 1}"] = ""
        return env

    def git(self, *args: str, cwd: Optional[Path] = None, auth: bool = False, timeout: int = 600) -> str:
        env = self.git_env() if auth else {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        env.pop("GITHUB_TOKEN", None)
        p = subprocess.run(["git", *args], cwd=str(cwd) if cwd else None, env=env, capture_output=True,
                           text=True, timeout=timeout, creationflags=NO_WINDOW)
        if p.returncode != 0:
            out = (p.stderr or p.stdout).strip()
            if self.token:
                out = out.replace(self.token, "***")
            raise GitHubToolError(f"git {args[0]} failed: {out[-600:]}")
        return p.stdout.strip()

    def remote_url(self, repo: str) -> str:
        return f"{self.git_base}/{repo}.git"


# ---------------------------------------------------------------------- tools
def tool_repos(gh: GitHub) -> list[dict]:
    out, page = [], 1
    while page <= 5:
        batch = gh.req("GET", "/user/repos", params={"per_page": 100, "page": page, "sort": "pushed"})
        if not batch:
            break
        for r in batch:
            try:
                check_repo(r["full_name"])
            except GitHubToolError:
                continue
            out.append({"repo": r["full_name"], "private": r["private"],
                        "default_branch": r["default_branch"], "pushed_at": r.get("pushed_at"),
                        "description": r.get("description") or ""})
        page += 1
    return out


def tool_read(gh: GitHub, repo: str, path: str = "", ref: Optional[str] = None) -> dict:
    repo = check_repo(repo)
    params = {"ref": ref} if ref else None
    data = gh.req("GET", f"/repos/{repo}/contents/{path.strip('/')}", params=params)
    if isinstance(data, list):
        return {"type": "dir", "path": path, "entries": [
            {"name": e["name"], "type": e["type"], "size": e.get("size", 0)} for e in data]}
    if data.get("type") != "file":
        return {"type": data.get("type"), "path": path}
    raw = base64.b64decode(data.get("content") or "")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"type": "file", "path": path, "size": len(raw), "binary": True}
    return {"type": "file", "path": path, "size": len(raw), "sha": data.get("sha"),
            "truncated": len(text) > MAX_FILE, "content": text[:MAX_FILE]}


def tool_search(gh: GitHub, repo: str, query: str) -> list[dict]:
    repo = check_repo(repo)
    data = gh.req("GET", "/search/code", params={"q": f"{query} repo:{repo}", "per_page": 30})
    return [{"path": i["path"], "url": i["html_url"]} for i in data.get("items", [])]


def tool_clone(gh: GitHub, repo: str, fresh: bool = False) -> dict:
    """Make (or refresh) a local copy. Returns its folder for the agent to edit and test in."""
    repo = check_repo(repo)
    info = gh.repo_info(repo)
    default = info["default_branch"]
    dest = workdir() / repo.replace("/", "__")
    if fresh and dest.exists():
        dest = workdir() / f"{repo.replace('/', '__')}-{time.strftime('%Y%m%d-%H%M%S')}"
    if (dest / ".git").exists():
        gh.git("fetch", "--prune", "origin", cwd=dest, auth=True)
        status = gh.git("status", "--short", cwd=dest)
        branch = gh.git("rev-parse", "--abbrev-ref", "HEAD", cwd=dest)
        note = ("Existing copy refreshed (fetched). It has uncommitted changes."
                if status else "Existing copy refreshed (fetched).")
        if not status and branch == default:
            gh.git("merge", "--ff-only", f"origin/{default}", cwd=dest)
    else:
        gh.git("clone", "--depth", "50", "--branch", default, gh.remote_url(repo), str(dest), auth=True)
        branch, note = default, "Cloned."
    # Lock the copy down: no pushes or stored credentials from the agent's own shell.
    gh.git("config", "remote.origin.pushurl", "PUSH-DISABLED--use-the-github_push_branch-tool", cwd=dest)
    gh.git("config", "credential.helper", "", cwd=dest)
    me = gh.me()
    gh.git("config", "user.name", f"Odysseus (for {me.get('login', 'you')})", cwd=dest)
    gh.git("config", "user.email",
           f"{me.get('id', 0)}+{me.get('login', 'odysseus')}@users.noreply.github.com", cwd=dest)
    return {"path": str(dest), "repo": repo, "default_branch": default, "current_branch": branch,
            "head": gh.git("rev-parse", "--short", "HEAD", cwd=dest), "note": note}


def tool_push_branch(gh: GitHub, path: str, branch: str, message: str) -> dict:
    """Commit everything changed in the copy and push it to odysseus/<branch>."""
    dest = checkout_path(path)
    url = gh.git("remote", "get-url", "origin", cwd=dest)
    repo = check_repo(url.removeprefix(gh.git_base + "/").removesuffix(".git"))
    default = gh.repo_info(repo)["default_branch"]
    target = work_branch(branch, default)
    if not (message or "").strip():
        raise GitHubToolError("Write a short commit message describing the change.")
    current = gh.git("rev-parse", "--abbrev-ref", "HEAD", cwd=dest)
    if current != target:
        gh.git("checkout", "-B", target, cwd=dest)
    gh.git("add", "-A", cwd=dest)
    if gh.git("status", "--porcelain", cwd=dest):
        gh.git("commit", "-q", "-m", message.strip(), cwd=dest)
    elif gh.git("rev-list", "--count", f"origin/{default}..HEAD", cwd=dest) == "0":
        raise GitHubToolError("There are no changes to push yet.")
    gh.git("push", gh.remote_url(repo), f"HEAD:refs/heads/{target}", cwd=dest, auth=True)
    return {"repo": repo, "branch": target, "commit": gh.git("rev-parse", "--short", "HEAD", cwd=dest),
            "base": default, "next": "Open a pull request with github_open_pull_request."}


def tool_open_pr(gh: GitHub, repo: str, branch: str, title: str, body: str = "",
                 draft: bool = False) -> dict:
    repo = check_repo(repo)
    default = gh.repo_info(repo)["default_branch"]
    head = work_branch(branch, default)
    owner = repo.split("/")[0]
    existing = gh.req("GET", f"/repos/{repo}/pulls", params={"head": f"{owner}:{head}", "state": "open"})
    if existing:
        pr = existing[0]
        return {"number": pr["number"], "url": pr["html_url"], "note": "A pull request for this branch was already open."}
    note = "\n\n---\n_Opened by Odysseus. Review and merge it yourself when you're happy with it._"
    pr = gh.req("POST", f"/repos/{repo}/pulls", json={
        "title": title.strip() or head, "head": head, "base": default,
        "body": (body or "").strip() + note, "draft": bool(draft)})
    return {"number": pr["number"], "url": pr["html_url"], "base": default, "head": head}


def _head_sha(gh: GitHub, repo: str, number: int) -> tuple[dict, str]:
    pr = gh.req("GET", f"/repos/{repo}/pulls/{int(number)}")
    return pr, pr["head"]["sha"]


def tool_pr_status(gh: GitHub, repo: str, number: int) -> dict:
    repo = check_repo(repo)
    pr, sha = _head_sha(gh, repo, number)
    runs = gh.req("GET", f"/repos/{repo}/commits/{sha}/check-runs", params={"per_page": 100})
    checks = [{"name": c["name"], "status": c["status"], "conclusion": c.get("conclusion")}
              for c in runs.get("check_runs", [])]
    pending = [c for c in checks if c["status"] != "completed"]
    failed = [c for c in checks if c["conclusion"] in ("failure", "timed_out", "cancelled", "action_required")]
    summary = ("no checks ran" if not checks else "checks still running" if pending
               else "some checks failed" if failed else "all checks passed")
    return {"number": pr["number"], "url": pr["html_url"], "state": pr["state"], "merged": pr.get("merged", False),
            "mergeable": pr.get("mergeable"), "head_sha": sha[:7], "summary": summary, "checks": checks}


def tool_failed_logs(gh: GitHub, repo: str, number: int, lines: int = 120) -> list[dict]:
    """The end of the log for every failed job on the pull request's latest commit."""
    repo = check_repo(repo)
    _, sha = _head_sha(gh, repo, number)
    runs = gh.req("GET", f"/repos/{repo}/actions/runs", params={"head_sha": sha, "per_page": 20})
    out = []
    for run in runs.get("workflow_runs", []):
        if run.get("conclusion") not in ("failure", "timed_out"):
            continue
        jobs = gh.req("GET", f"/repos/{repo}/actions/runs/{run['id']}/jobs")
        for job in jobs.get("jobs", []):
            if job.get("conclusion") not in ("failure", "timed_out"):
                continue
            steps = [s["name"] for s in job.get("steps", []) if s.get("conclusion") == "failure"]
            try:
                log = gh.req("GET", f"/repos/{repo}/actions/jobs/{job['id']}/logs") or ""
            except GitHubToolError as e:
                log = str(e)
            tail = "\n".join(str(log).splitlines()[-max(20, min(int(lines), 400)):])
            out.append({"workflow": run.get("name"), "job": job["name"], "failed_steps": steps, "log_tail": tail})
    return out or [{"note": "No failed GitHub Actions jobs for this pull request's latest commit."}]


def tool_comment(gh: GitHub, repo: str, number: int, body: str) -> dict:
    repo = check_repo(repo)
    c = gh.req("POST", f"/repos/{repo}/issues/{int(number)}/comments", json={"body": body})
    return {"url": c["html_url"]}


def tool_issues(gh: GitHub, repo: str, state: str = "open") -> list[dict]:
    repo = check_repo(repo)
    items = gh.req("GET", f"/repos/{repo}/issues", params={"state": state if state in ("open", "closed", "all") else "open",
                                                            "per_page": 50})
    return [{"number": i["number"], "title": i["title"], "state": i["state"],
             "is_pull_request": "pull_request" in i, "url": i["html_url"]} for i in items]


def tool_issue(gh: GitHub, repo: str, number: int) -> dict:
    repo = check_repo(repo)
    i = gh.req("GET", f"/repos/{repo}/issues/{int(number)}")
    comments = gh.req("GET", f"/repos/{repo}/issues/{int(number)}/comments", params={"per_page": 50})
    return {"number": i["number"], "title": i["title"], "state": i["state"], "body": (i.get("body") or "")[:20000],
            "comments": [{"by": c["user"]["login"], "body": c["body"][:4000]} for c in comments]}


# ---------------------------------------------------------------------- server
def build_server(gh: Optional[GitHub] = None):
    from mcp.server.fastmcp import FastMCP

    gh = gh or GitHub()
    mcp = FastMCP("github", instructions=(
        "Work on the user's GitHub repos through pull requests. Typical flow: github_clone -> edit and "
        "run tests in the returned folder with your own tools -> github_push_branch -> "
        "github_open_pull_request -> github_pr_status until checks finish -> if they fail, "
        "github_failed_logs, fix, push again. Never ask for the token; you can't merge, the user does."))

    def run(fn, *a, **k):
        try:
            return fn(gh, *a, **k)
        except GitHubToolError as e:
            return {"error": str(e)}
        except (httpx.HTTPError, subprocess.SubprocessError, OSError) as e:
            return {"error": f"{type(e).__name__}: {e}"}

    @mcp.tool()
    def github_repos() -> Any:
        """List the GitHub repos this connector may work on."""
        return run(tool_repos)

    @mcp.tool()
    def github_read(repo: str, path: str = "", ref: str = "") -> Any:
        """Read a file, or list a folder, in a repo on GitHub (no local copy needed)."""
        return run(tool_read, repo, path, ref or None)

    @mcp.tool()
    def github_search_code(repo: str, query: str) -> Any:
        """Search a repo's code on GitHub."""
        return run(tool_search, repo, query)

    @mcp.tool()
    def github_clone(repo: str, fresh: bool = False) -> Any:
        """Make or refresh a local copy of a repo and return its folder. Edit files and run tests
        there with your own file and shell tools, then use github_push_branch."""
        return run(tool_clone, repo, fresh)

    @mcp.tool()
    def github_push_branch(path: str, branch: str, message: str) -> Any:
        """Commit all changes in a local copy and push them to the branch odysseus/<branch>.
        Never pushes to the main branch."""
        return run(tool_push_branch, path, branch, message)

    @mcp.tool()
    def github_open_pull_request(repo: str, branch: str, title: str, body: str = "", draft: bool = False) -> Any:
        """Open a pull request from odysseus/<branch> into the repo's main branch for the user to review."""
        return run(tool_open_pr, repo, branch, title, body, draft)

    @mcp.tool()
    def github_pr_status(repo: str, number: int) -> Any:
        """A pull request's state and its checks (GitHub Actions builds and tests)."""
        return run(tool_pr_status, repo, number)

    @mcp.tool()
    def github_failed_logs(repo: str, number: int, lines: int = 120) -> Any:
        """The end of the logs of failed checks on a pull request, to diagnose and fix them."""
        return run(tool_failed_logs, repo, number, lines)

    @mcp.tool()
    def github_comment(repo: str, number: int, body: str) -> Any:
        """Comment on an issue or pull request."""
        return run(tool_comment, repo, number, body)

    @mcp.tool()
    def github_issues(repo: str, state: str = "open") -> Any:
        """List a repo's issues and pull requests."""
        return run(tool_issues, repo, state)

    @mcp.tool()
    def github_issue(repo: str, number: int) -> Any:
        """Read one issue or pull request with its comments."""
        return run(tool_issue, repo, number)

    return mcp


def main():
    build_server().run("stdio")


if __name__ == "__main__":
    main()
