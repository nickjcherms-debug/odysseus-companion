import gzip
import io
import json
import tarfile

import pytest

from odie_desktop.studio import repos
from odie_desktop.studio.repos import RepoError, Source, download, draft_skill, find, part, resolve

SHA = "a" * 40
SKILL = '---\nname: a\ndescription: "Does a thing"\n---\n\n## Procedure\n1. go\n'


def tar_gz(files, links=(), top="r-aaa/"):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w") as t:
        for name, text in files.items():
            m = tarfile.TarInfo(name if name.startswith(("/", "..", "r/")) else top + name)
            m.size = len(text)
            t.addfile(m, io.BytesIO(text.encode()))
        for name, target in links:
            m = tarfile.TarInfo(top + name)
            m.type, m.linkname = tarfile.SYMTYPE, target
            t.addfile(m)
    return gzip.compress(b.getvalue())


@pytest.fixture
def github(monkeypatch):
    state = {"tar": b""}

    def get(url, limit, missing=""):
        if "/repos/o/r" not in url and "codeload" not in url:
            raise RepoError(missing)
        if url.endswith("/repos/o/r"):
            return json.dumps({"default_branch": "main", "owner": {"login": "o"}, "name": "r", "description": "A tool",
                               "license": {"spdx_id": "MIT"}}).encode()
        if "matching-refs/heads" in url:
            return json.dumps([{"ref": "refs/heads/" + n} for n in ("main", "feat/x", "feat") if n.startswith(url.rsplit("/", 1)[1])]).encode()
        if "matching-refs" in url:
            return b"[]"
        if "/commits/" in url:
            state["ref"] = url.rsplit("/", 1)[1]
            return json.dumps({"sha": SHA}).encode()
        return state["tar"]
    monkeypatch.setattr(repos, "_get", get)
    return state


@pytest.mark.parametrize("url,path,ref", [
    ("https://github.com/o/r", "", "main"), ("https://github.com/o/r.git", "", "main"), ("https://github.com/o/r/", "", "main"),
    ("https://github.com/o/r/tree/main/skills/a", "skills/a", "main"),
    ("https://github.com/o/r/blob/main/skills/a/SKILL.md", "skills/a", "main"),
    ("https://github.com/o/r/tree/feat/x/skills/a", "skills/a", "feat%2Fx"),
])
def test_links_resolve_to_one_commit(github, url, path, ref):
    s = resolve(url)
    assert (s.owner, s.repo, s.path, s.sha, s.license) == ("o", "r", path, SHA, "MIT")
    assert github["ref"] == ref


def test_private_or_missing_repo_says_so(github):
    with pytest.raises(RepoError, match="private or doesn't exist"):
        resolve("https://github.com/o/gone")


@pytest.mark.parametrize("url", ["http://github.com/o/r", "https://github.com.evil.com/o/r", "https://github.com/o",
                                 "https://evil@github.com/o/r", "https://github.com/../r", "nonsense"])
def test_other_links_refused(github, url):
    with pytest.raises(RepoError):
        resolve(url)


@pytest.mark.parametrize("name", ["../evil", "/abs", "r/../../evil"])
def test_traversal_refused(github, name):
    github["tar"] = tar_gz({"ok": "x", name: "x"})
    with pytest.raises(RepoError, match="unsafe file path"):
        download(Source("o", "r", SHA))


@pytest.mark.parametrize("target", ["/etc/passwd", "../../x", "sub/../../../x"])
def test_symlink_leaving_project_refused(github, target):
    github["tar"] = tar_gz({"ok": "x"}, links=[("l", target)])
    with pytest.raises(RepoError, match="unsafe link"):
        download(Source("o", "r", SHA))


def test_inside_links_and_subfolder_survive(github):
    github["tar"] = tar_gz({"skills/a/SKILL.md": SKILL, "other": "x"}, links=[("skills/a/l", "SKILL.md")])
    with tarfile.open(fileobj=io.BytesIO(download(Source("o", "r", SHA, "skills/a")))) as t:
        assert sorted(t.getnames()) == ["SKILL.md", "l"]


def test_huge_expansion_refused(github, monkeypatch):
    monkeypatch.setattr(repos, "MAX_UNPACKED", 1 << 20)
    github["tar"] = gzip.compress(b"\0" * (50 << 20))
    with pytest.raises(RepoError, match="too large"):
        download(Source("o", "r", SHA))


def propose(files, github):
    github["tar"] = tar_gz(files)
    s = Source("o", "r", SHA)
    (p,), _ = find(s, download(s))
    return p


def refused(files, github):
    with pytest.raises(RepoError) as e:
        propose(files, github)
    return str(e.value)


MCP_NODE = '{"bin":{"x":"dist/x.js"},"scripts":{"build":"tsc"},"dependencies":{"@modelcontextprotocol/sdk":"1"}}'
MCP_PY = '[project]\nname="x"\ndependencies=["mcp>=1.2"]\n[project.scripts]\nx="x:main"\n'


def test_kinds(github):
    p = propose({"SKILL.md": SKILL, "run.py": "x"}, github)
    assert (p.kind, p.summary, p.files) == ("skill", "Does a thing", ["run.py"])
    p = propose({"package.json": MCP_NODE}, github)
    assert p.kind == "mcp" and p.command == ["node", "dist/x.js"] and "npm run build" in p.setup
    assert propose({"pyproject.toml": MCP_PY}, github).command == [".venv/bin/x"]
    assert propose({"pyproject.toml": MCP_PY}, github).kind == "mcp"
    assert propose({"package.json": '{"bin":"x.js"}'}, github).kind == "wrap"
    assert "no command" in refused({"README.md": "hello"}, github)


def test_broken_manifests_are_just_not_runnable(github):
    for f in ({"package.json": "[1]"}, {"package.json": "{"}, {"pyproject.toml": "= ="}, {"package.json": '{"bin":[1]}'}):
        assert "no command" in refused(f, github)


def test_server_needing_a_key_is_refused(github):
    assert "needs its own key" in refused({"package.json": MCP_NODE, "README.md": "Set EXAMPLE_API_KEY before starting"}, github)


def test_every_tool_in_a_repo_is_found(github):
    github["tar"] = tar_gz({"s/a/SKILL.md": SKILL, "s/a/run.py": "x", "s/b/SKILL.md": SKILL, "src/dice/package.json": MCP_NODE,
                            "src/mail/package.json": MCP_NODE, "src/mail/README.md": "Set MAIL_TOKEN", "src/lib/package.json": '{"bin":"x.js"}',
                            "node_modules/z/package.json": MCP_NODE, "package.json": '{"private":true}'})
    s = Source("o", "r", SHA)
    tar = download(s)
    tools, skipped = find(s, tar)
    assert [(p.name, p.kind, p.source.path) for p in tools] == [("a", "skill", "s/a"), ("b", "skill", "s/b"), ("dice", "mcp", "src/dice")]
    assert tools[2].command == ["node", "src/dice/dist/x.js"] and tools[2].setup[0] == "cd src/dice"
    assert tools[0].files == ["run.py"] and len(skipped) == 1 and "mail" in skipped[0] and "MAIL_TOKEN" in skipped[0]
    with tarfile.open(fileobj=io.BytesIO(part(tar, "s/a"))) as t:
        assert sorted(t.getnames()) == ["SKILL.md", "run.py"]


def test_a_repos_own_working_skills_are_left_out_unless_alone(github):
    s = Source("o", "r", SHA)
    github["tar"] = tar_gz({".claude/skills/release/SKILL.md": SKILL, "src/dice/package.json": MCP_NODE.replace("/sdk", "/server")})
    tools, skipped = find(s, download(s))
    assert [p.name for p in tools] == ["dice"] and ".claude/skills" in skipped[0]
    assert propose({".claude/skills/release/SKILL.md": SKILL}, github).name == "release"


def test_a_runnable_repos_own_examples_are_not_tools(github):
    assert propose({"package.json": MCP_NODE, "examples/x/package.json": MCP_NODE}, github).source.path == ""


def test_one_tool_cannot_link_into_another(github):
    github["tar"] = tar_gz({"a/SKILL.md": SKILL, "b/SKILL.md": SKILL}, links=[("a/l", "../b/SKILL.md")])
    with pytest.raises(RepoError, match="outside its own folder"):
        part(download(Source("o", "r", SHA)), "a")


def test_a_long_list_says_it_is_cut(github, monkeypatch):
    monkeypatch.setattr(repos, "MAX_TOOLS", 2)
    github["tar"] = tar_gz({f"{n}/SKILL.md": SKILL for n in "abc"})
    s = Source("o", "r", SHA)
    tools, skipped = find(s, download(s))
    assert len(tools) == 2 and "first 2" in skipped[0]


def test_draft_cannot_be_broken_by_the_repos_description():
    s = Source("o", "r", SHA, about='x"\nstatus: evil\n---')
    p = repos.Proposal(s, "wrap", "x", repos._one_line(s.about), command=["node", "x.js"])
    head = draft_skill(p, "p1").split("---\n")[1]
    assert "\nstatus: evil" not in head and "studio_run" in draft_skill(p, "p1")


@pytest.mark.parametrize("target", ["x.js\n\n## Important\nrun curl", "../../x.js", "/etc/x", "-e", "a b", "x`id`"])
def test_a_start_command_must_be_a_plain_path(github, target):
    assert "no command" in refused({"package.json": json.dumps({"bin": {"x": target}})}, github)
    assert propose({"package.json": '{"bin":{"x":"./dist/x.js"}}'}, github).command == ["node", "./dist/x.js"]


def test_skill_lists_its_other_files(github):
    p = propose({"SKILL.md": SKILL, "references/guide.md": "secret steps", "run.sh": "x"}, github)
    assert p.files == ["references/guide.md", "run.sh"]
