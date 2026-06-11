#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Offline smoke tests for goal_hook.py — no Devin CLI or LLM calls needed.

  python tests/smoke_test.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(REPO, "hooks", "goal_hook.py")

spec = importlib.util.spec_from_file_location("goal_hook", HOOK)
gh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gh)

PY = "python" if shutil.which("python") else "python3"
PASS_CHECK = '%s -c "import sys; sys.exit(0)"' % PY
FAIL_CHECK = '%s -c "import sys; sys.exit(1)"' % PY

failures = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print("  [%s] %s%s" % (status, name, (" — " + detail) if (detail and not cond) else ""))
    if not cond:
        failures.append(name)


def write_state(proj, **overrides):
    state = {
        "version": 1,
        "condition": "test condition",
        "check": FAIL_CHECK,
        "max_turns": 30,
        "status": "active",
        "set_at_ts": gh.time.time(),
        "turns": 0,
        "eval_failures": 0,
    }
    state.update(overrides)
    path = os.path.join(proj, ".devin", "goal.local.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f)
    return path


def read_state(proj):
    with open(os.path.join(proj, ".devin", "goal.local.json"), encoding="utf-8") as f:
        return json.load(f)


def run_stop(payload=None):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = gh.handle_stop(payload or {"hook_event_name": "Stop", "stop_hook_active": False})
    return rc, out.getvalue()


def main():
    tmp = tempfile.mkdtemp(prefix="goal-smoke-")
    os.environ["DEVIN_PROJECT_DIR"] = tmp
    os.environ.pop("DEVIN_GOAL_EVAL", None)
    print("project dir: %s" % tmp)

    # 1. no state -> allow stop silently
    rc, out = run_stop()
    check("no state: allows stop", rc == 0 and out == "", repr(out))

    # 2. active + failing check -> block with reason, turn counted
    write_state(tmp)
    rc, out = run_stop()
    decision = json.loads(out) if out else {}
    check("failing check: blocks", decision.get("decision") == "block", out[:120])
    check("failing check: reason mentions goal", "GOAL ACTIVE" in decision.get("reason", ""))
    check("failing check: turn counted", read_state(tmp)["turns"] == 1)

    # 3. active + passing check -> achieved, allow stop
    write_state(tmp, check=PASS_CHECK)
    rc, out = run_stop()
    st = read_state(tmp)
    check("passing check: allows stop", rc == 0 and out == "", repr(out[:120]))
    check("passing check: achieved", st["status"] == "achieved" and "achieved_at" in st)

    # 4. achieved/cleared/stale states are no-ops
    for status in ("achieved", "cleared", "stale", "expired"):
        write_state(tmp, status=status)
        rc, out = run_stop()
        check("status=%s: no-op" % status, rc == 0 and out == "")

    # 5. turn limit -> expired
    write_state(tmp, turns=3, max_turns=3)
    rc, out = run_stop()
    check("turn limit: allows stop", rc == 0 and out == "")
    check("turn limit: expired", read_state(tmp)["status"] == "expired")

    # 6. time limit -> expired
    write_state(tmp, set_at_ts=gh.time.time() - 3600, max_minutes=1)
    rc, out = run_stop()
    check("time limit: expired", read_state(tmp)["status"] == "expired")

    # 7. SessionStart fresh -> stale
    write_state(tmp)
    gh.handle_session_start({"hook_event_name": "SessionStart", "source": "startup"})
    check("session start (startup): stale", read_state(tmp)["status"] == "stale")

    # 8. SessionStart resume -> keep active, reset counters
    write_state(tmp, turns=7)
    gh.handle_session_start({"hook_event_name": "SessionStart", "source": "resume"})
    st = read_state(tmp)
    check("session start (resume): active + turns reset",
          st["status"] == "active" and st["turns"] == 0 and "resumed_ts" in st)

    # 9. evaluator recursion guard
    write_state(tmp)
    os.environ["DEVIN_GOAL_EVAL"] = "1"
    stdin_backup = sys.stdin
    sys.stdin = io.StringIO('{"hook_event_name":"Stop"}')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = gh.main()
    sys.stdin = stdin_backup
    os.environ.pop("DEVIN_GOAL_EVAL")
    check("eval guard: no-op", rc == 0 and out.getvalue() == "" and read_state(tmp)["turns"] == 0)

    # 10. verdict parsing
    check("verdict: plain", gh.parse_verdict('{"met": true, "reason": "ok"}') == {"met": True, "reason": "ok"})
    check("verdict: embedded", (gh.parse_verdict('bla\n{"met": false, "reason": "x"}\n') or {}).get("met") is False)
    check("verdict: picks last", (gh.parse_verdict('{"met": false, "reason":"a"} then {"met": true, "reason":"b"}') or {}).get("met") is True)
    check("verdict: none", gh.parse_verdict("no json here") is None)

    # 11. check output appears in block reason
    write_state(tmp, check='%s -c "print(\'MAGIC_OUTPUT_42\'); import sys; sys.exit(1)"' % PY)
    rc, out = run_stop()
    check("block reason includes check output", "MAGIC_OUTPUT_42" in (json.loads(out).get("reason") if out else ""))

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    if failures:
        print("FAILED: %d test(s): %s" % (len(failures), ", ".join(failures)))
        return 1
    print("All smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
