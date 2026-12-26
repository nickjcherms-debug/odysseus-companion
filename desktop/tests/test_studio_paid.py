import threading
import time

import pytest

from odie_desktop import vault as vault_mod
from odie_desktop.studio.jobs import Jobs
from odie_desktop.studio.paid import SYSTEM, PaidAI, PaidError
from odie_desktop.vault import STUDIO_TOKENS, Vault, ceiling
from test_studio_jobs import wait


class Store:
    def __init__(self):
        self.d = {}

    def load(self):
        return dict(self.d)

    def save(self, d):
        self.d = dict(d)


class Account:
    signed_in = True

    def __init__(self, vault):
        self.vault, self.settings, self.spent, self.cap, self.up, self.reported = vault, {"paused": False}, 0.0, 10.0, True, []

    def call(self, method, path, body=None):
        if not self.up:
            return 0, None
        if path == "/api/settings":
            return 200, self.settings
        if path == "/api/usage":
            return 200, {"cap_usd": self.cap, "months": [{"month": time.strftime("%Y-%m", time.gmtime()), "cost_usd": self.spent},
                                                         {"month": "2020-01", "cost_usd": 999}]}
        self.reported.append((path, body))
        return 200, {}


@pytest.fixture
def paid(monkeypatch):
    v = Vault(Store())
    v.set_key("claude", "sk-test-0123456789abcdef")
    sent = []

    def claude(key, model, system, messages, max_tokens):
        sent.append((model, system, messages, max_tokens))
        return "the answer", 1000, 2000
    monkeypatch.setitem(vault_mod.CALLS, "claude", claude)
    p = PaidAI(Account(v), Jobs())
    p.sent = sent
    return p


def test_ceiling_counts_every_byte_as_a_token():
    assert ceiling(5, 25, "é" * 499_500, 8000) == pytest.approx(5.2)


def test_card_shows_exactly_what_is_sent_and_approval_sends_it_once(paid):
    j = paid.ask("Write a shader", "void main() {}")
    assert paid.sent == [] and j.state == "waiting"
    paid.jobs.decide(j.id, True)
    wait(j)
    (model, system, messages, limit), = paid.sent
    assert model in j.details and j.details.endswith(system + "\n\n" + messages[0]["content"]) and limit == STUDIO_TOKENS
    assert j.result == {"answer": "the answer", "cost_usd": 0.044}
    assert paid.vault.spent("claude") == pytest.approx(0.044)
    assert paid.account.reported == [("/api/studio/spend", {"cost_usd": 0.044})]


def test_decline_sends_and_spends_nothing(paid):
    j = paid.ask("x")
    paid.jobs.decide(j.id, False)
    time.sleep(0.05)
    assert paid.sent == [] and paid.vault.spent() == 0 and paid.account.reported == []


def test_refused_request_costs_nothing_but_a_broken_one_counts_in_full(paid, monkeypatch):
    def refuse(*a):
        raise RuntimeError("HTTP 400: no")
    monkeypatch.setitem(vault_mod.CALLS, "claude", refuse)
    j = paid.ask("x")
    paid.jobs.decide(j.id, True)
    assert wait(j).state == "failed" and paid.vault.spent() == pytest.approx(0)

    def cut(*a):
        raise TimeoutError("timed out")
    monkeypatch.setitem(vault_mod.CALLS, "claude", cut)
    j = paid.ask("x")
    paid.jobs.decide(j.id, True)
    assert wait(j).state == "failed" and paid.vault.spent() == pytest.approx(ceiling(4, 20, SYSTEM + "x", STUDIO_TOKENS))


def test_no_card_when_it_could_not_be_paid(paid):
    a = paid.account
    for change, back, text in [
        (lambda: paid.vault.set_paused(True), lambda: paid.vault.set_paused(False), "paused"),
        (lambda: a.settings.update(paused=True), lambda: a.settings.update(paused=False), "paused"),
        (lambda: setattr(a, "spent", 9.95), lambda: setattr(a, "spent", 0), "monthly budget"),
        (lambda: setattr(a, "up", False), lambda: setattr(a, "up", True), "nothing was sent"),
        (lambda: paid.vault.set_options({"providers": {"claude": {"cap": 0.01}}}),
         lambda: paid.vault.set_options({"providers": {"claude": {"cap": None}}}), "monthly claude cap"),
    ]:
        change()
        with pytest.raises(PaidError, match=text):
            paid.ask("x")
        back()
    with pytest.raises(PaidError, match="no openai key"):
        paid.ask("x", provider="openai")
    with pytest.raises(PaidError, match="too much"):
        paid.ask("x" * 100_001)
    assert paid.jobs.waiting() == []


def test_everything_is_checked_again_at_approval(paid):
    j = paid.ask("x")
    paid.account.settings["paused"] = True
    paid.jobs.decide(j.id, True)
    assert wait(j).state == "failed" and paid.sent == []
    paid.account.settings["paused"] = False
    j = paid.ask("x")
    paid.vault.set_options({"studio": {"claude": {"out": 500}}})  # price raised after the card was shown
    paid.jobs.decide(j.id, True)
    assert "changed after you approved" in wait(j).result["error"] and paid.sent == []


def test_jobs_side_by_side_cannot_pass_the_cap_together(paid):
    one = ceiling(4, 20, SYSTEM + "x", STUDIO_TOKENS)
    paid.vault.set_options({"providers": {"claude": {"cap": round(one * 1.5, 4)}}})
    js = [paid.ask("x") for _ in range(5)]
    gate = threading.Barrier(5)

    def go(j):
        gate.wait()
        paid.jobs.decide(j.id, True)
    ts = [threading.Thread(target=go, args=(j,)) for j in js]
    [t.start() for t in ts]
    [t.join() for t in ts]
    [wait(j) for j in js]
    assert 1 <= len(paid.sent) and paid.vault.spent("claude") <= one * 1.5


def test_saving_studio_prices_leaves_odies_own_alone(paid):
    before = paid.vault.setting("claude")
    assert paid.vault.set_options({"studio": {"claude": {"model": "claude-sonnet-5-6", "in": "2", "out": "10"}}})["ok"]
    assert paid.vault.setting("claude") == before and paid.vault.studio_setting("claude")["model"] == "claude-sonnet-5-6"


def test_monthly_budget_holds_when_cards_are_approved_together(paid):
    one = ceiling(4, 20, SYSTEM + "x", STUDIO_TOKENS)
    a = paid.account
    a.cap = one * 1.5
    real = a.call

    def counting(method, path, body=None):
        r = real(method, path, body)
        if path == "/api/studio/spend":
            a.spent += body["cost_usd"]
        time.sleep(0.02)
        return r
    a.call = counting
    vault_mod.CALLS["claude"] = lambda *x: (paid.sent.append(x) or "a", 0, STUDIO_TOKENS)  # each costs nearly the most
    js = [paid.ask("x") for _ in range(4)]
    [paid.jobs.decide(j.id, True) for j in js]
    [wait(j) for j in js]
    assert len(paid.sent) == 1 and a.spent <= a.cap


def test_spend_reaches_the_budget_even_after_a_timeout_or_a_lost_report(paid, monkeypatch):
    most = ceiling(4, 20, SYSTEM + "x", STUDIO_TOKENS)

    def cut(*a):
        paid.account.up = False  # the connection drops midway, for the Worker too
        raise TimeoutError
    monkeypatch.setitem(vault_mod.CALLS, "claude", cut)
    j = paid.ask("x")
    paid.jobs.decide(j.id, True)
    wait(j)
    assert paid.account.reported == []
    paid.account.up = True
    paid.ask("y")
    assert sum(b["cost_usd"] for _, b in paid.account.reported) == pytest.approx(most, abs=1e-5)


def test_title_never_shows_less_than_the_most(paid):
    paid.vault.set_options({"studio": {"claude": {"in": 0.1, "out": 1.5}}})
    j = paid.ask("x")
    assert "$0.02" in j.title  # 0.0121 rounded up
