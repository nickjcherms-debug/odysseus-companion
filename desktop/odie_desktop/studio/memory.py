"""One memory: Odysseus searches, adds to and forgets from Odie's memory on the owner's Worker."""
from __future__ import annotations

import urllib.parse

from .jobs import Job, Jobs
from .ody_api import OdyApi

HOW_TO = {
    "name": "shared-memory", "category": "general", "status": "published",
    "description": "Use the memory Odysseus shares with Odie: search it for anything about the owner, save lasting facts",
    "when_to_use": "When a task is about the owner, their family, preferences or projects, or they ask you to remember or forget.",
    "procedure": ["Call search_shared_memory with the topic before you start.",
                  "When the owner states a lasting fact, call add_shared_memory with one plain sentence.",
                  "When the owner asks you to forget something, search for it, then call forget_shared_memory with its id."],
    "pitfalls": ["Never save passwords, keys, card numbers or anything the owner didn't say.",
                 "If memory is unavailable, say so and carry on without it."],
}
DOWN = "Shared memory is unavailable right now. Answer without it and say so."


class MemoryDown(Exception):
    pass


class SharedMemory:
    def __init__(self, account):
        self.account = account

    def _call(self, method, path, body=None):
        status, data = self.account.call(method, path, body) if self.account.signed_in else (0, None)
        if status == 400:
            raise MemoryDown((data or {}).get("error") or "That can't be saved.")
        if status != 200:
            raise MemoryDown(DOWN)
        return data

    def search(self, query: str) -> list[dict]:
        return self._call("POST", "/api/memory/search", {"query": query[:2000]})["items"]

    def add(self, text: str) -> None:
        self._call("POST", "/api/memory", {"texts": [text]})

    def forget(self, mem_id: str) -> None:
        self._call("DELETE", "/api/memory/" + urllib.parse.quote(mem_id, safe=""))

    @staticmethod
    def _in_odysseus(ody: OdyApi) -> list[str]:
        texts = [" ".join(str(m.get("text") or "").split()) for m in ody.call("GET", "/api/memory")["memory"]]
        return list(dict.fromkeys(t for t in texts if t))

    def copy_from_odysseus(self, ody: OdyApi, jobs: Jobs) -> Job:
        """A card listing what Odysseus remembers. Approving copies it, then switches Odysseus's own memory off."""
        listed = texts = self._in_odysseus(ody)
        long = [t for t in texts if len(t) > 2000]
        texts = [t for t in texts if len(t) <= 2000]

        def run(_job):
            if self._in_odysseus(ody) != listed:
                self.copy_from_odysseus(ody, jobs)
                return {"message": "Odysseus's memories changed while this waited. Check the new card."}
            have = {m["text"] for m in self._call("GET", "/api/memory")["items"]}
            new = [t for t in texts if t not in have]
            for i in range(0, len(new), 100):
                self._call("POST", "/api/memory", {"texts": new[i:i + 100]})
            # Only once everything is safely in Odie's memory.
            for key in ("memory_enabled", "auto_memory"):
                ody.call("PUT", "/api/prefs/" + key, {"value": False})
            if not any(s["name"] == HOW_TO["name"] for s in ody.call("GET", "/api/skills")["skills"]):
                ody.call("POST", "/api/skills/add", HOW_TO)
            return {"message": f"Copied {len(new)}. Odysseus now uses Odie's memory."}
        note = f"\n\nNot copied, too long: {len(long)}. They stay in Odysseus." if long else ""
        return jobs.propose(
            "copy_memory", f"Share one memory: copy {len(texts)} from Odysseus to Odie",
            "Odysseus's own memory is then switched off. Nothing is deleted from it, so you can switch it back on in its "
            "settings.\n\nThis would be copied:\n\n" + "\n".join(f"- {t}" for t in texts) + note, run)
