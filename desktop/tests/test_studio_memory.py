import pytest

from odie_desktop.studio.jobs import Jobs
from odie_desktop.studio.memory import MemoryDown, SharedMemory
from test_studio_jobs import wait


class Worker:
    signed_in = True

    def __init__(self):
        self.saved, self.up, self.fail_after = [], True, None

    def call(self, method, path, body=None):
        if not self.up:
            return 0, None
        if path == "/api/memory" and method == "GET":
            return 200, {"items": [{"id": str(i), "kind": "fact", "text": t} for i, t in enumerate(self.saved)]}
        if path == "/api/memory":
            if self.fail_after is not None and len(self.saved) >= self.fail_after:
                return 0, None
            self.saved += body["texts"]
            return 200, {"added": len(body["texts"])}
        if path.startswith("/api/studio/"):
            return 200, []
        return 200, {"items": [{"id": "1", "kind": "fact", "text": self.saved[0]}]}


class Ody:
    def __init__(self, texts):
        self.texts, self.calls = texts, []

    def call(self, method, path, body=None, **k):
        self.calls.append((method, path, body))
        return {"memory": [{"text": t} for t in self.texts], "skills": []}


def test_down_is_said_plainly():
    w = Worker()
    w.up = False
    with pytest.raises(MemoryDown, match="unavailable right now"):
        SharedMemory(w).search("x")
    w.up, w.signed_in = True, False
    with pytest.raises(MemoryDown):
        SharedMemory(w).add("x")


def test_copy_shows_everything_then_switches_odysseus_off():
    w, ody, jobs = Worker(), Ody([f"fact {i}" for i in range(230)] + ["fact 1", ""]), Jobs()
    w.saved = ["fact 0"]
    j = SharedMemory(w).copy_from_odysseus(ody, jobs)
    assert "- fact 229" in j.details and w.saved == ["fact 0"] and len(ody.calls) == 1
    jobs.decide(j.id, True)
    assert wait(j).state == "done" and sorted(w.saved) == sorted({f"fact {i}" for i in range(230)})
    assert ("PUT", "/api/prefs/memory_enabled", {"value": False}) in ody.calls
    assert ("PUT", "/api/prefs/auto_memory", {"value": False}) in ody.calls
    assert not any(m == "DELETE" for m, *_ in ody.calls)


def test_a_failed_copy_leaves_odysseus_memory_on_and_a_retry_finishes():
    w, ody, jobs = Worker(), Ody([f"fact {i}" for i in range(150)]), Jobs()
    w.fail_after = 100
    m = SharedMemory(w)
    j = m.copy_from_odysseus(ody, jobs)
    jobs.decide(j.id, True)
    assert wait(j).state == "failed" and not any(m == "PUT" for m, *_ in ody.calls)
    w.fail_after = None
    j = m.copy_from_odysseus(ody, jobs)
    jobs.decide(j.id, True)
    assert wait(j).state == "done" and len(w.saved) == len(set(w.saved)) == 150


def test_a_memory_added_while_the_card_waits_brings_up_a_new_card():
    w, ody, jobs = Worker(), Ody(["one"]), Jobs()
    j = SharedMemory(w).copy_from_odysseus(ody, jobs)
    ody.texts.append("two")
    jobs.decide(j.id, True)
    assert "changed" in wait(j).result["message"] and w.saved == [] and not any(m == "PUT" for m, *_ in ody.calls)
    new, = jobs.waiting()
    assert "- two" in new.details
    jobs.decide(new.id, True)
    assert wait(new).state == "done" and w.saved == ["one", "two"]


def test_line_breaks_do_not_make_copies_twice():
    w, ody, jobs = Worker(), Ody(["one\n  two"]), Jobs()
    for _ in range(2):
        j = SharedMemory(w).copy_from_odysseus(ody, jobs)
        jobs.decide(j.id, True)
        wait(j)
    assert w.saved == ["one two"]
