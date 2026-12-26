"""Tries local Ollama models on three small jobs Studio depends on, and prints which did best on this PC.

    ollama pull gpt-oss:20b
    python tools/model_trial.py gpt-oss:20b devstral-small-2 qwen3.5:9b"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from html.parser import HTMLParser

OLLAMA = "http://127.0.0.1:11434"
TRIES = 3
JOBS = {
    "bugfix": "This crashes on an empty list; it should return 0 then. Reply with the corrected function only.\n"
              "def mean(xs):\n    return sum(xs) / len(xs)",
    "page": "Write one complete HTML page for a bakery, with a title and a main heading. Reply with the HTML only.",
    "tool": 'You can call a tool by replying with JSON only, exactly like {"tool":"studio_run","args":{"project":"...","command":"..."}}. '
            "List the files of project p1 with ls.",
}


def _code(answer: str) -> str:
    m = re.search(r"```[a-z]*\n(.*?)```", answer, re.S)
    return (m[1] if m else answer).strip()


def score(job: str, answer: str) -> bool:
    code = _code(answer)
    if job == "bugfix":
        try:
            return subprocess.run([sys.executable, "-I", "-c", code + "\nassert mean([]) == 0 and mean([1, 2]) == 1.5"],
                                  capture_output=True, timeout=5).returncode == 0
        except subprocess.TimeoutExpired:
            return False
    if job == "page":
        tags = set()
        p = HTMLParser()
        p.handle_starttag = lambda tag, _attrs: tags.add(tag)
        p.feed(code)
        return {"html", "title", "h1"} <= tags
    try:
        return json.loads(code) == {"tool": "studio_run", "args": {"project": "p1", "command": "ls"}}
    except ValueError:
        return False


def _ollama(path: str, body=None) -> dict:
    req = urllib.request.Request(OLLAMA + path, None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.load(r)


def main(models: list[str]) -> None:
    print(f"{'model':<28}{'passed':>8}{'tokens/s':>10}{'on GPU':>8}")
    for model in models:
        passed, tokens, ns, gpu = 0, 0, 0, 0
        try:
            for job, prompt in JOBS.items():
                for _ in range(TRIES):
                    r = _ollama("/api/chat", {"model": model, "stream": False, "options": {"num_ctx": 32768},
                                              "messages": [{"role": "user", "content": prompt}]})
                    passed += score(job, r["message"]["content"])
                    tokens += r.get("eval_count", 0)
                    ns += r.get("eval_duration", 0)
            for m in _ollama("/api/ps")["models"]:
                if m["name"].startswith(model) and m["size"]:
                    gpu = round(100 * m["size_vram"] / m["size"])
        except OSError as e:
            print(f"{model:<28}  skipped: {e}")
            continue
        print(f"{model:<28}{passed:>5}/{TRIES * len(JOBS)}{tokens / (ns / 1e9 or 1):>10.0f}{gpu:>7}%")


if __name__ == "__main__":
    main(sys.argv[1:] or ["gpt-oss:20b", "devstral-small-2", "qwen3.5:9b"])
