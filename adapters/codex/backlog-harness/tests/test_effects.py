import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from codex_backlog.effects import EffectLedger, UncertainEffect


def test_exact_replay_and_conflicting_intent(tmp_path):
    ledger = EffectLedger(tmp_path / "effects.db")
    assert ledger.perform("one", {"a": 1}, lambda: {"ok": True}) == {"ok": True}
    assert ledger.perform("one", {"a": 1}, lambda: pytest.fail("replayed")) == {"ok": True}
    with pytest.raises(UncertainEffect):
        ledger.begin("one", {"a": 2})
    with pytest.raises(UncertainEffect):
        EffectLedger(ledger.path).check_halt()


def test_restart_halts_unresolved_intent(tmp_path):
    ledger = EffectLedger(tmp_path / "effects.db")
    ledger.begin("one", {})
    ledger.check_halt()
    restarted = EffectLedger(ledger.path)
    with pytest.raises(UncertainEffect):
        restarted.check_halt()
    with pytest.raises(UncertainEffect):
        ledger.begin("two", {})


def test_siblings_do_not_halt_each_other(tmp_path):
    ledger = EffectLedger(tmp_path / "effects.db")
    barrier = threading.Barrier(2)
    def execute(number):
        def action():
            barrier.wait(timeout=3)
            ledger.check_halt()
            return {"number": number}
        return ledger.perform(str(number), {}, action)
    with ThreadPoolExecutor(2) as executor:
        assert list(executor.map(execute, range(2))) == [{"number": 0}, {"number": 1}]
    EffectLedger(ledger.path).check_halt()


def test_action_failure_and_identity_conflict_halt(tmp_path):
    ledger = EffectLedger(tmp_path / "effects.db")
    ledger.begin("one", {})
    ledger.acknowledge("one", {"nonce": "a"})
    with pytest.raises(UncertainEffect):
        ledger.acknowledge("one", {"nonce": "b"})
    assert ledger.lookup("one") is None
    with pytest.raises(UncertainEffect):
        ledger.check_halt()
