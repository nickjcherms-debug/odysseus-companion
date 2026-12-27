"""Installing without the sealed workspace, with a stand-in for Odysseus."""
from odie_desktop.studio import installer, repos
from odie_desktop.studio.jobs import Jobs
from odie_desktop.studio.repos import Source
from odie_desktop.studio.workspace import Workspace
from test_studio_jobs import wait
from test_studio_repos import SHA, SKILL, tar_gz


class Ody:
    def call(self, method, path, body=None, **k):
        return {"skill": {"name": body["name"]}} if path.endswith("/add") else {"skills": []} if path == "/api/skills" else []


def test_no_workspace_is_said_first_told_once_and_leaves_nothing_behind(monkeypatch, tmp_path):
    space = Workspace()
    monkeypatch.setattr(space, "_probe", lambda: False)
    monkeypatch.setattr(repos, "resolve", lambda url: Source("o", "r", SHA))
    monkeypatch.setattr(repos, "_get", lambda *a, **k: tar_gz(
        {"a/SKILL.md": SKILL, "b/SKILL.md": SKILL, "b/run.py": "x", "c/SKILL.md": SKILL, "c/run.py": "x"}))
    i = installer.Installer(space, Jobs(), Ody(), tmp_path / "studio.json")
    card = i.read("x")
    assert "isn't set up, and 2 of these 3 need it" in card.details
    i.jobs.decide(card.id, True)
    said = wait(card).result["message"]
    assert "Finished 1 of 3: a." in said and "- b, c: The sealed workspace" in said and said.count("Press Set up") == 1
    assert [r["name"] for r in i._load()] == ["a"]
