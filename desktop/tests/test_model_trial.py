import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from model_trial import score  # noqa: E402


def test_scores_answers_by_running_the_check():
    assert score("bugfix", "```python\ndef mean(xs):\n    return sum(xs) / len(xs) if xs else 0\n```")
    assert not score("bugfix", "```python\ndef mean(xs):\n    return sum(xs) / len(xs)\n```")
    assert not score("bugfix", "while True: pass")
    assert score("page", "<!doctype html><html lang='en'><title>x</title><main><h1>Hi</h1></main></html>")
    assert not score("page", "Here is your page!")
    assert score("tool", '{"tool":"studio_run","args":{"project":"p1","command":"ls"}}')
    assert not score("tool", "I would run ls")
