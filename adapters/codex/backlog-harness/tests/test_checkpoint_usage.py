import json
import sqlite3

from codex_backlog.checkpoint_usage import report


def test_checkpoint_receipts_join_only_their_invocation_and_count_new_outcomes(tmp_path):
    state = tmp_path / "run"
    state.mkdir()
    project = tmp_path.resolve()
    item = "notification"
    values = dict(input_tokens=1234, cached_input_tokens=1200, output_tokens=30)
    with sqlite3.connect(state / "dispatch-receipts.sqlite3") as db:
        db.execute("CREATE TABLE receipts(action,item,evidence,state,detail)")
        for n in range(3):
            packet = {"outcomes": [{"id":"row-45","kind":"fix_verified","evidence":"proof.md"}]}
            receipt = {"version":1, "invocation":str(n), "handoff":packet}
            db.execute("INSERT INTO receipts VALUES('checkpoint',?,?,'finished',?)",
                       (item,str(n),json.dumps(receipt) if n < 2 else "Verify remaining work"))
    usage = tmp_path / "usage.sqlite"
    with sqlite3.connect(usage) as db:
        db.execute("CREATE TABLE metadata(project)")
        db.execute("INSERT INTO metadata VALUES(?)", (str(project),))
        db.execute("CREATE TABLE turns(data)")
        for key, identity, root in [(item, "0", True), (item,"0",False),("other","0",False)]:
            turn = {"usage": values, "complete":True,"thread_id":str(root),"turn_id":"same",
                    "root":root, "samples":2,"exact_requests":2}
            data = json.dumps({"item_id":key,"execution_id":identity,"measurement":turn})
            db.executemany("INSERT INTO turns VALUES(?)",[(data,), (data,)])
    first, second, legacy = report(project, state, usage, item)
    assert first["requests_confirmed"] == 4 and first["child_threads_measured"] == 1
    assert first["fresh_input"] == 68 and first["cached_input"] == 2400
    assert first["recorded_tokens_per_new_outcome"] == 2528
    assert second["new_reported_outcomes"]["fix_verified"] == 0 and second["fresh_input"] is None
    assert legacy["invocation"] is None and legacy["new_reported_outcomes"] is None
