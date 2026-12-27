"""Approval cards. Whatever a card describes runs once, and only after the owner approves it here or on the phone."""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

EXPIRES = 24 * 3600
PHONE_LIMIT = 20_000  # characters; a longer card could not be shown whole on the phone
KEEP_DONE = 50


@dataclass
class Job:
    kind: str
    title: str
    details: str = ""
    id: str = field(default_factory=lambda: secrets.token_hex(8))
    state: str = "waiting"  # waiting, running, done, declined, failed or expired
    result: dict = field(default_factory=dict)
    created: float = field(default_factory=time.time)
    edit: Optional[str] = None  # text the owner may change before approving
    cancel: Optional[Callable[[], None]] = field(default=None, repr=False)  # cleans up if it's declined or expires
    choices: list = field(default_factory=list)  # {name, about, text} each, when the owner may take only some
    picked: Optional[list] = None  # positions in choices; None means all of them
    cleared: bool = False  # off the page, but Odysseus can still ask how it ended

    @property
    def phone_text(self) -> str:
        """The phone can't edit the instructions or choose, so it shows all of it as part of the card."""
        if self.choices:
            return (f"{self.details}\n\nApproving here installs all {len(self.choices)}. To choose, use the PC.\n\n"
                    + "\n\n".join(f"{c['name']} ({c['about']})\n{c['text']}" for c in self.choices))
        return self.details + (f"\n\nInstructions Odysseus will follow:\n\n{self.edit}" if self.edit else "")

    @property
    def fits_phone(self) -> bool:
        return len(self.phone_text.encode("utf-16-le")) // 2 <= PHONE_LIMIT  # the Worker counts as JavaScript does

    def public(self) -> dict:
        return {**{k: v for k, v in vars(self).items() if k not in ("cancel", "picked")}, "pc_only": not self.fits_phone,
                "choices": [{k: c[k] for k in ("name", "about")} for c in self.choices]}  # the page asks for a text when it's opened


class Jobs:
    def __init__(self, log: Callable[[str], None] = lambda m: None):
        self._jobs: dict[str, Job] = {}
        self._actions: dict[str, Callable[[Job], dict]] = {}
        self._lock = threading.Lock()
        self._log = log
        self._account = None
        self._polling = False

    # ---- cards ------------------------------------------------------------------------------
    def propose(self, kind: str, title: str, details: str, action: Callable[[Job], dict],
                edit: Optional[str] = None, cancel: Optional[Callable[[], None]] = None, choices: list = ()) -> Job:
        job = Job(kind, title, details, edit=edit, cancel=cancel, choices=list(choices))
        with self._lock:
            finished = [j for j in self._jobs.values() if j.state not in ("waiting", "running")]
            for old in finished[:-KEEP_DONE]:
                del self._jobs[old.id]
            self._jobs[job.id], self._actions[job.id] = job, action
        self._mirror(job)
        return job

    def start(self, kind: str, title: str, action: Callable[[Job], dict]) -> Job:
        """Something that needs no approval but may take a while."""
        job = Job(kind, title, state="running")
        with self._lock:
            self._jobs[job.id] = job
        threading.Thread(target=self._run, args=(job, action), daemon=True).start()
        return job

    def _expire(self):
        for j in self._jobs.values():
            if j.state == "waiting" and time.time() - j.created > EXPIRES:
                j.state = "expired"
                self._actions.pop(j.id, None)
                self._clean(j)
                threading.Thread(target=self._phone, args=("DELETE", "/api/studio/approvals/" + j.id), daemon=True).start()

    def _clean(self, job: Job):
        if job.cancel:
            threading.Thread(target=self._run, args=(Job("cleanup", job.title), lambda _: job.cancel()), daemon=True).start()

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            self._expire()
            return self._jobs.get(job_id)

    def waiting(self) -> list[Job]:
        with self._lock:
            self._expire()
            return [j for j in self._jobs.values() if j.state == "waiting"]

    def recent(self) -> list[Job]:
        with self._lock:
            self._expire()
            return list(self._jobs.values())[-20:]

    def clear(self) -> None:
        """Takes finished cards off the page. Ones waiting for the owner or still working stay."""
        with self._lock:
            for j in self._jobs.values():
                j.cleared = j.cleared or j.state not in ("waiting", "running")

    def edit(self, job_id: str, text: str) -> bool:
        with self._lock:
            j = self._jobs.get(job_id)
            if not j or j.state != "waiting" or j.edit is None:
                return False
            j.edit = text
            return True

    def pick(self, job_id: str, picked: list) -> bool:
        """Which of a card's choices the owner wants. Anything but real positions is refused."""
        with self._lock:
            j = self._jobs.get(job_id)
            if (not j or j.state != "waiting" or not picked
                    or not all(type(i) is int and 0 <= i < len(j.choices) for i in picked)):
                return False
            j.picked = sorted(set(picked))
            return True

    def decide(self, job_id: str, approve: bool, from_phone: bool = False) -> Optional[Job]:
        """Returns the job if this decision counted, or None if it was already handled."""
        with self._lock:
            self._expire()
            job = self._jobs.get(job_id)
            if not job or job.state != "waiting":
                return None
            job.state = "running" if approve else "declined"  # leaves "waiting" under the lock: one action, ever
            action = self._actions.pop(job_id)
        if not from_phone:
            self._phone("DELETE", "/api/studio/approvals/" + job.id)
        if approve:
            threading.Thread(target=self._run, args=(job, action), daemon=True).start()
        else:
            self._clean(job)
        return job

    def _run(self, job: Job, action):
        try:
            result = action(job) or {}
            job.result, job.state = result, "done"
        except Exception as e:  # noqa: BLE001 - shown on the card
            self._log(f"Studio {job.kind} failed: {type(e).__name__}: {e}")
            job.result, job.state = {"error": str(e) or "It didn't work."}, "failed"

    # ---- the same cards on the phone ------------------------------------------------------------
    def mirror(self, account) -> None:
        self._account = account
        # Cards end when this app closes, so any still on the phone are dead.
        threading.Thread(target=self._phone, args=("DELETE", "/api/studio/approvals"), daemon=True).start()

    def _phone(self, method, path, body=None):
        if not self._account or not self._account.signed_in:
            return 0, None
        return self._account.call(method, path, body)

    def _mirror(self, job: Job):
        if not job.fits_phone or not self._account:
            return

        def send():
            self._phone("POST", "/api/studio/approvals", {"id": job.id, "title": job.title, "details": job.phone_text})
            if job.state != "waiting":  # decided here while it was being sent
                self._phone("DELETE", "/api/studio/approvals/" + job.id)
            self._poll()
        threading.Thread(target=send, daemon=True).start()

    def poll_once(self):
        status, items = self._phone("GET", "/api/studio/decisions")
        for d in items if status == 200 and isinstance(items, list) else []:
            self.decide(str(d.get("id")), d.get("approve") is True, from_phone=True)

    def _poll(self):
        with self._lock:
            if self._polling:
                return
            self._polling = True
        try:
            while self.waiting():
                time.sleep(3)
                self.poll_once()
        finally:
            self._polling = False
