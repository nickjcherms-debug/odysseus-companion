import threading
import time

from odie_desktop.studio import jobs as jobs_mod
from odie_desktop.studio.jobs import Jobs


def wait(job, seconds=5):
    end = time.time() + seconds
    while job.state in ("waiting", "running") and time.time() < end:
        time.sleep(0.01)
    return job


class Account:
    signed_in = True

    def __init__(self, status=200):
        self.status, self.calls, self.decisions = status, [], []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.endswith("/decisions"):
            d, self.decisions = self.decisions, []
            return self.status, d
        return self.status, {"ok": True}


def test_runs_once_even_when_many_approve():
    jobs, runs = Jobs(), []
    j = jobs.propose("trial", "t", "d", lambda job: runs.append(1) or {"ok": True})
    ts = [threading.Thread(target=jobs.decide, args=(j.id, True)) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wait(j).state == "done" and runs == [1]
    assert jobs.decide(j.id, True) is None


def test_declined_never_runs():
    jobs, runs = Jobs(), []
    j = jobs.propose("trial", "t", "d", lambda job: runs.append(1))
    jobs.decide(j.id, False)
    assert jobs.decide(j.id, True) is None and j.state == "declined" and runs == []


def test_waiting_job_expires():
    jobs = Jobs()
    j = jobs.propose("trial", "t", "d", lambda job: {})
    j.created -= jobs_mod.EXPIRES + 1
    assert jobs.waiting() == [] and jobs.decide(j.id, True) is None and j.state == "expired"


def test_failure_keeps_a_plain_message():
    jobs = Jobs()

    def bad(job):
        raise RuntimeError("Start Odysseus first.")
    j = jobs.propose("install", "t", "d", bad)
    jobs.decide(j.id, True)
    assert wait(j).state == "failed" and j.result == {"error": "Start Odysseus first."}


def test_phone_and_pc_together_run_it_once(monkeypatch):
    monkeypatch.setattr(Jobs, "_poll", lambda self: None)
    jobs, acct, runs = Jobs(), Account(), []
    jobs.mirror(acct)
    j = jobs.propose("trial", "t", "d", lambda job: runs.append(1))
    time.sleep(0.1)
    assert ("POST", "/api/studio/approvals", {"id": j.id, "title": "t", "details": "d"}) in acct.calls
    acct.decisions = [{"id": j.id, "approve": True}, {"id": j.id, "approve": True}]
    jobs.decide(j.id, True)
    jobs.poll_once()
    wait(j)
    assert runs == [1] and ("DELETE", "/api/studio/approvals/" + j.id, None) in acct.calls


def test_phone_approval_works_and_worker_down_does_not_block_the_pc(monkeypatch):
    monkeypatch.setattr(Jobs, "_poll", lambda self: None)
    jobs, acct = Jobs(), Account()
    jobs.mirror(acct)
    j = jobs.propose("trial", "t", "d", lambda job: {"ok": 1})
    acct.decisions = [{"id": j.id, "approve": True}]
    jobs.poll_once()
    assert wait(j).state == "done"
    acct.status = 0
    j = jobs.propose("trial", "t", "d", lambda job: {"ok": 1})
    jobs.poll_once()
    assert j.state == "waiting"
    jobs.decide(j.id, True)
    assert wait(j).state == "done"


def test_a_card_too_long_for_the_phone_stays_on_the_pc():
    jobs, acct = Jobs(), Account()
    jobs.mirror(acct)
    j = jobs.propose("paid", "t", "x" * 20_001, lambda job: {})
    time.sleep(0.05)
    assert not any(m == "POST" for m, *_ in acct.calls) and j.public()["pc_only"]


def test_only_editable_waiting_cards_can_be_edited():
    jobs = Jobs()
    a = jobs.propose("install", "t", "d", lambda job: {"text": job.edit}, edit="old")
    b = jobs.propose("install", "t", "d", lambda job: {})
    assert jobs.edit(a.id, "new") and not jobs.edit(b.id, "new")
    jobs.decide(a.id, True)
    assert wait(a).result == {"text": "new"} and not jobs.edit(a.id, "late")


def test_expired_and_leftover_cards_leave_the_phone(monkeypatch):
    monkeypatch.setattr(Jobs, "_poll", lambda self: None)
    jobs, acct = Jobs(), Account()
    jobs.mirror(acct)
    time.sleep(0.05)
    assert acct.calls == [("DELETE", "/api/studio/approvals", None)]  # cards from before a restart
    j = jobs.propose("trial", "t", "d", lambda job: {})
    j.created -= jobs_mod.EXPIRES + 1
    jobs.waiting()
    time.sleep(0.05)
    assert ("DELETE", "/api/studio/approvals/" + j.id, None) in acct.calls


def test_phone_gets_the_instructions_too_and_length_is_counted_its_way():
    jobs, acct = Jobs(), Account()
    jobs.mirror(acct)
    jobs.propose("install", "t", "d", lambda job: {}, edit="Do X")
    time.sleep(0.05)
    sent = next(b for m, p, b in acct.calls if m == "POST")
    assert sent["details"].endswith("Do X")
    j = jobs.propose("paid", "t", "\U0001F600" * 15_000, lambda job: {})  # 30,000 characters to JavaScript
    assert j.public()["pc_only"]


def test_choices_are_checked_and_the_phone_gets_every_text():
    jobs = Jobs()
    job = jobs.propose("install_many", "t", "d", lambda j: {"message": str(j.picked)},
                       choices=[{"name": n, "about": "skill", "text": "do " + n} for n in "abc"])
    assert "installs all 3" in job.phone_text and "do c" in job.phone_text
    assert job.public()["choices"][0] == {"name": "a", "about": "skill"}
    for bad in ([], [3], [-1], ["0"], [True]):
        assert not jobs.pick(job.id, bad)
    assert jobs.pick(job.id, [2, 0, 2])
    jobs.decide(job.id, True)
    assert wait(job).result["message"] == "[0, 2]" and not jobs.pick(job.id, [1])


def test_clear_keeps_waiting_cards_and_the_answers():
    jobs = Jobs()
    done, waiting = (jobs.propose("install", t, "", lambda j: {"message": "ok"}) for t in "ab")
    jobs.decide(done.id, True)
    wait(done)
    jobs.clear()
    assert done.cleared and not waiting.cleared and jobs.get(done.id).result == {"message": "ok"}
