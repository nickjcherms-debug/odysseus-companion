"""Reads a public GitHub repo at one exact version and says what Studio can make of it.
Nothing from the repo runs here, and its text is only ever shown, never followed."""
from __future__ import annotations

import io
import json
import posixpath
import re
import tarfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field, replace

API = "https://api.github.com"
CODELOAD = "https://codeload.github.com"
MAX_DOWNLOAD = 200 << 20
MAX_UNPACKED = 500 << 20
MAX_FILES = 50_000
MAX_TOOLS = 100  # on one card


class RepoError(Exception):
    """Something the owner should read."""


@dataclass
class Source:
    owner: str
    repo: str
    sha: str
    path: str = ""
    license: str = ""
    about: str = ""

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}/tree/{self.sha}" + (f"/{self.path}" if self.path else "")


@dataclass
class Proposal:
    source: Source
    kind: str  # skill, mcp, wrap or none
    name: str
    summary: str
    reason: str = ""
    setup: list = field(default_factory=list)    # shell lines, run sealed with internet
    command: list = field(default_factory=list)  # how to start it, inside its project folder
    skill_md: str = ""
    files: list = field(default_factory=list)    # what a skill brings besides its instructions


def _get(url: str, limit: int, missing: str = "") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "OdysseusStudio", "Accept": "application/vnd.github+json, */*"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404 and missing:
            raise RepoError(missing) from None
        if e.code in (403, 429):
            raise RepoError("GitHub is limiting requests from this network. Try again in an hour.") from None
        raise RepoError(f"GitHub answered with an error ({e.code}). Try again later.") from None
    except OSError as e:
        raise RepoError(f"Couldn't reach GitHub ({e}).") from None
    if len(data) > limit:
        raise RepoError("This repo is too large for Studio (over 200 MB).")
    return data


def resolve(url: str) -> Source:
    u = urllib.parse.urlsplit(url.strip())
    bits = [urllib.parse.unquote(b) for b in u.path.split("/") if b]
    if u.scheme != "https" or u.netloc.lower() not in ("github.com", "www.github.com") or len(bits) < 2:
        raise RepoError("Paste a link that starts with https://github.com/ and names a repo.")
    owner, repo = bits[0], bits[1].removesuffix(".git")
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", b) for b in (owner, repo)) or any(b in (".", "..") for b in bits):
        raise RepoError("That isn't a GitHub repo link.")
    base = f"{API}/repos/{owner}/{repo}"
    gone = f"{owner}/{repo} is private or doesn't exist. Studio reads public repos only for now."
    info = json.loads(_get(base, 1 << 20, gone))
    if info.get("private"):
        raise RepoError(gone)
    ref, path = info["default_branch"], ""
    if len(bits) > 3 and bits[2] in ("tree", "blob"):
        rest = "/".join(bits[3:])
        # A branch name may contain slashes, so the longest branch or tag that fits wins.
        names = []
        for kind in ("heads", "tags"):
            found = json.loads(_get(f"{base}/git/matching-refs/{kind}/{urllib.parse.quote(bits[3])}", 4 << 20))
            names += [r["ref"].split("/", 2)[2] for r in found]
        ref = max((n for n in names if rest == n or rest.startswith(n + "/")), key=len, default=bits[3])
        path = rest[len(ref):].strip("/")
        if bits[2] == "blob":
            path = posixpath.dirname(path)
    sha = json.loads(_get(f"{base}/commits/{urllib.parse.quote(ref, safe='')}", 8 << 20,
                          "That branch or version doesn't exist."))["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RepoError("GitHub didn't give an exact version.")
    spdx = (info.get("license") or {}).get("spdx_id") or ""
    return Source(info["owner"]["login"], info["name"], sha, path,
                  spdx if spdx not in ("", "NOASSERTION") else "", str(info.get("description") or "")[:200])


def _gunzip(data: bytes) -> bytes:
    """Unpacks with a hard limit, so a small archive can't fill the PC's memory."""
    d = zlib.decompressobj(31)
    out = d.decompress(data, MAX_UNPACKED + 1)
    if len(out) > MAX_UNPACKED:
        raise RepoError("This repo is too large for Studio (over 500 MB unpacked).")
    return out


def download(src: Source) -> bytes:
    """The files under src.path as a clean, uncompressed tar: only files, folders and links that stay inside."""
    raw = _get(f"{CODELOAD}/{src.owner}/{src.repo}/tar.gz/{src.sha}", MAX_DOWNLOAD, "GitHub couldn't pack that version.")
    prefix = src.path + "/" if src.path else ""
    out = io.BytesIO()
    count = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(_gunzip(raw)), mode="r:") as t, tarfile.open(fileobj=out, mode="w") as clean:
            for m in t:
                name = m.name
                if name.startswith("/") or "\\" in name or ".." in name.split("/"):
                    raise RepoError("Refused: this repo contains an unsafe file path.")
                name = name.partition("/")[2]  # GitHub puts everything in one top folder
                if not name.startswith(prefix) or name == prefix or not name[len(prefix):]:
                    continue
                name = name[len(prefix):]
                count += 1
                if count > MAX_FILES:
                    raise RepoError("This repo has too many files for Studio.")
                n = tarfile.TarInfo(name)
                if m.isfile():
                    n.size, n.mode = m.size, 0o755 if m.mode & 0o100 else 0o644
                    clean.addfile(n, t.extractfile(m))
                elif m.issym():
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(name), m.linkname))
                    if m.linkname.startswith("/") or target.split("/")[0] == "..":
                        raise RepoError("Refused: this repo contains an unsafe link.")
                    n.type, n.linkname = tarfile.SYMTYPE, m.linkname
                    clean.addfile(n)
                elif m.isdir():
                    n.type, n.mode = tarfile.DIRTYPE, 0o755
                    clean.addfile(n)
                else:
                    raise RepoError("Refused: this repo contains an unsafe kind of file.")
    except (tarfile.TarError, zlib.error):
        raise RepoError("The download from GitHub was damaged. Try again.") from None
    if not count:
        raise RepoError("There's nothing in that folder of the repo.")
    return out.getvalue()


def _title(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "project"


def _one_line(text) -> str:
    return " ".join(str(text or "").split())[:200]


def _obj(v) -> dict:
    return v if isinstance(v, dict) else {}


def _node(text: str) -> tuple[list, list, bool]:
    try:
        p = _obj(json.loads(text))
    except ValueError:
        return [], [], False
    b = p.get("bin")
    target = b if isinstance(b, str) else next((v for v in _obj(b).values() if isinstance(v, str)), "")
    # This path ends up in instructions a model follows, so it has to be a plain path inside the repo.
    if not re.fullmatch(r"(\./)?[A-Za-z0-9_@][A-Za-z0-9._@/-]*", target) or ".." in target.split("/"):
        target = ""
    setup = ["npm install --no-audit --no-fund"] + (["npm run build"] if "build" in _obj(p.get("scripts")) else [])
    return setup, ["node", target] if target else [], bool({"@modelcontextprotocol/sdk", "@modelcontextprotocol/server"} & set(_obj(p.get("dependencies"))))


def _python(text: str) -> tuple[list, list, bool]:
    try:
        p = _obj(tomllib.loads(text).get("project"))
    except tomllib.TOMLDecodeError:
        return [], [], False
    script = next(iter(_obj(p.get("scripts"))), "")
    deps = [re.split(r"[^A-Za-z0-9_-]", str(d))[0].lower() for d in p.get("dependencies") or []]
    return (["python3 -m venv .venv", ".venv/bin/pip install -q ."],
            [f".venv/bin/{script}"] if re.fullmatch(r"[A-Za-z0-9._-]+", script) else [], bool({"mcp", "fastmcp"} & set(deps)))


def find(src: Source, tar: bytes) -> tuple[list[Proposal], list[str]]:
    """Everything in the repo Studio can install, and why the rest can't be. A repo that is one tool gives just that one."""
    files, texts = [], {}
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        for m in t:
            if m.isfile():
                files.append(m.name)
                if m.size <= 400_000 and re.match(r"(SKILL\.md|package\.json|pyproject\.toml|readme.*|\.env.*)$", posixpath.basename(m.name), re.I):
                    texts[m.name] = t.extractfile(m).read().decode("utf-8", "replace")

    def look(folder: str) -> Proposal:
        cut = len(folder) + 1 if folder else 0
        inside = {k[cut:]: v for k, v in texts.items() if k.startswith(folder + "/" if folder else "")}
        path = "/".join(x for x in (src.path, folder) if x)
        return inspect(replace(src, path=path, about="" if folder else src.about),
                       [f[cut:] for f in files if f.startswith(folder + "/" if folder else "")],
                       {k: v for k, v in inside.items() if "/" not in k})

    def folders(*names: str) -> list[str]:
        return sorted({posixpath.dirname(f) for f in texts if "/" in f and posixpath.basename(f) in names and "node_modules" not in f.split("/")})

    root = look("")
    if root.kind == "skill":
        return [root], []
    tools, skipped = [root] if root.kind != "none" else [], []
    skills = folders("SKILL.md")
    # A repo that runs by itself often has examples and test packages inside, so those count only when it doesn't.
    packages = [d for d in folders("package.json", "pyproject.toml") if d not in skills] if root.kind == "none" and not root.command else []
    # Skills in hidden folders such as .claude are for the people working on the repo, unless they're all it has.
    own = [d for d in skills if any(x.startswith(".") for x in d.split("/"))]
    if tools or len(own) < len(skills) or any(look(d).kind == "mcp" for d in packages):
        skills = [d for d in skills if d not in own]
        if own:
            skipped.append(f"{len(own)} skills for working on the repo itself, in {own[0].rpartition('/')[0] or own[0]}. To add one, paste its folder's link.")
    for d in skills + packages:
        if len(tools) >= MAX_TOOLS:
            skipped.append(f"Only the first {MAX_TOOLS} are listed. Paste the link of a folder inside the repo to see others.")
            break
        p = look(d)
        if p.kind == "mcp":  # may build from files elsewhere in the repo, so it runs from the top with the whole repo there
            if not re.fullmatch(r"[A-Za-z0-9_@.][A-Za-z0-9_@./-]*", d):  # goes into a command
                continue
            p.setup, p.command = [f"cd {d}", *p.setup], [*p.command[:-1], f"{d}/{p.command[-1].removeprefix('./')}"]
        if p.kind in ("skill", "mcp"):
            tools.append(p)
        elif p.command and p.reason:  # a connector that can't be used, not just any package
            skipped.append(f"{p.name}: {p.reason}")
    if root.command and root.reason:
        skipped.insert(0, f"{root.name}: {root.reason}")
    if not tools:
        raise RepoError("\n".join(skipped) or root.reason)
    return tools, skipped


def part(tar: bytes, folder: str) -> bytes:
    """One folder of a cleaned tar, as a tar of its own."""
    if not folder:
        return tar
    out = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(tar)) as t, tarfile.open(fileobj=out, mode="w") as mine:
        for m in t:
            if not m.name.startswith(folder + "/"):
                continue
            m.name = m.name[len(folder) + 1:]
            if m.issym() and posixpath.normpath(posixpath.join(posixpath.dirname(m.name), m.linkname)).split("/")[0] == "..":
                raise RepoError("It links to files outside its own folder.")
            mine.addfile(m, t.extractfile(m) if m.isfile() else None)
    return out.getvalue()


def inspect(src: Source, files: list[str], texts: dict[str, str]) -> Proposal:
    """What one folder is. `texts` holds only the files directly in it."""
    name = _title(posixpath.basename(src.path) or src.repo)
    readme = next((v for k, v in texts.items() if k.lower() in ("readme.md", "readme", "readme.txt", "readme.rst")), "")
    p = Proposal(src, "none", name, _one_line(src.about))

    if "SKILL.md" in texts:
        p.kind, p.skill_md = "skill", texts["SKILL.md"]
        about = re.search(r"^description:\s*(.+)$", p.skill_md, re.M)
        p.summary = _one_line(about[1].strip("\"'")) if about else p.summary
        p.files = sorted(f for f in files if f != "SKILL.md" and not re.match(r"(license|readme)[^/]*$", f, re.I))
        return p

    setup, command, is_mcp = [], [], False
    for file, read in (("pyproject.toml", _python), ("package.json", _node)):
        if file in texts and not command:
            setup, command, is_mcp = read(texts[file])
    if not command:
        p.reason = "Studio found no command it can run and no skill in this repo."
        return p
    if is_mcp:
        hints = readme + "".join(v for k, v in texts.items() if k.startswith(".env"))
        key = re.search(r"\b[A-Z][A-Z0-9_]*_(?:KEY|TOKEN|SECRET|PASSWORD)\b", hints)
        if key:
            p.command = command
            p.reason = f"This connector needs its own key ({key[0]}). Studio can't hold keys for connectors yet."
            return p
    p.kind, p.setup, p.command = "mcp" if is_mcp else "wrap", setup, command
    return p


def draft_skill(p: Proposal, project: str) -> str:
    """A plain starting skill for a command-line tool. The owner reads and can edit it before it's installed."""
    about = p.summary or f"Use the {p.name} command-line tool"
    cmd = " ".join(p.command)
    return (f"---\nname: {p.name}\ndescription: {json.dumps(about)}\nversion: 1.0.0\ncategory: general\nstatus: published\n---\n\n"
            f"## When to Use\nWhen the task needs {p.name}.\n\n"
            f"## Procedure\n1. Call the tool `studio_run` with project `{project}` and command `{cmd} --help` to see its options.\n"
            f"2. Run it the same way with the options the task needs. Files go in and come out of its own project folder.\n\n"
            f"## Pitfalls\n- It has no internet unless the owner approves that run.\n")
