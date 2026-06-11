#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Devin CLI /goal — port of Claude Code's /goal feature.
https://code.claude.com/docs/en/goal

Registered as a global Stop + SessionStart hook (see %APPDATA%/devin/config.json).
State lives per-project in <project>/.devin/goal.local.json, managed by the
global `goal` skill (%APPDATA%/devin/skills/goal/SKILL.md).

Stop event:
  - no active goal            -> allow stop (exit 0, no output)
  - active goal, condition OK -> mark achieved, allow stop
  - active goal, not met      -> {"decision":"block","reason":...} forces another turn
Evaluation:
  - state["check"]  : deterministic shell command, exit 0 == met (preferred, free)
  - otherwise       : LLM evaluator via `devin -p --model <evaluator_model>`
SessionStart event (Claude Code parity):
  - fresh session -> stale any leftover active goal (goals don't leak across chats)
  - resume/continue -> keep goal, reset turn counter & timer
"""
import io
import json
import os
import re
import subprocess
import sys
import time

STATE_REL = os.path.join(".devin", "goal.local.json")
PROGRESS_REL = os.path.join(".devin", "goal-progress.md")
DEFAULT_MAX_TURNS = 30
DEFAULT_CHECK_TIMEOUT = 300       # seconds for the deterministic check command
EVAL_TIMEOUT = 240                # seconds for the LLM evaluator subprocess
DEFAULT_EVAL_MODEL = "swe"        # cheap fast model, like CC's Haiku default
MAX_EVAL_FAILURES = 2             # consecutive evaluator failures before giving up
RESUME_SOURCES = ("resume", "continue", "compact")

def project_dir():
    return os.environ.get("DEVIN_PROJECT_DIR") or os.getcwd()

def state_path():
    return os.path.join(project_dir(), STATE_REL)

def load_state():
    try:
        with io.open(state_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

def save_state(state):
    path = state_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        pass

def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")

def elapsed_str(started_ts):
    secs = max(0, int(time.time() - started_ts))
    return "%dm%02ds" % (secs // 60, secs % 60) if secs < 3600 else "%dh%02dm" % (secs // 3600, (secs % 3600) // 60)

def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=True))

# ---------------------------------------------------------------- evaluation

def run_check(state):
    """Deterministic check: exit code 0 == condition met."""
    cmd = state["check"]
    timeout = state.get("check_timeout") or DEFAULT_CHECK_TIMEOUT
    try:
        p = subprocess.run(cmd, shell=True, cwd=project_dir(), timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = (p.stdout or b"").decode("utf-8", "replace").strip()
        tail = out[-700:] if out else "(no output)"
        if p.returncode == 0:
            return True, "verification command passed: %s" % cmd
        return False, "verification command `%s` exited %d. Output tail:\n%s" % (cmd, p.returncode, tail)
    except subprocess.TimeoutExpired:
        return False, "verification command `%s` timed out after %ss" % (cmd, timeout)
    except Exception as e:
        return False, "verification command failed to run: %s" % e

def transcripts_dir():
    appdata = os.environ.get("APPDATA")
    if appdata:
        d = os.path.join(appdata, "devin", "cli", "transcripts")
        if os.path.isdir(d):
            return d
    home = os.path.expanduser("~")
    for d in (os.path.join(home, ".config", "devin", "cli", "transcripts"),):
        if os.path.isdir(d):
            return d
    return None

def conversation_evidence():
    """Best-effort: pull recent user/agent messages from this project's latest transcript."""
    tdir = transcripts_dir()
    if not tdir:
        return ""
    proj = project_dir()
    markers = {proj, proj.replace("\\", "\\\\"), proj.replace("\\", "/")}
    try:
        files = sorted((os.path.join(tdir, f) for f in os.listdir(tdir) if f.endswith(".json")),
                       key=os.path.getmtime, reverse=True)[:10]
    except Exception:
        return ""
    for path in files:
        try:
            with io.open(path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
            if not any(m in raw for m in markers):
                continue
            steps = json.loads(raw).get("steps", [])
            msgs = [s for s in steps if s.get("source") in ("user", "agent") and s.get("message")]
            lines = []
            for s in msgs[-12:]:
                text = s["message"].strip()
                if len(text) > 1500:
                    text = text[:700] + "\n...[truncated]...\n" + text[-700:]
                lines.append("[%s] %s" % (s["source"], text))
            return "\n\n".join(lines)[-12000:]
        except Exception:
            continue
    return ""

def read_progress():
    try:
        with io.open(os.path.join(project_dir(), PROGRESS_REL), "r", encoding="utf-8", errors="replace") as f:
            return f.read()[-4000:]
    except Exception:
        return ""

def llm_evaluate(state):
    """Independent LLM evaluator via a separate `devin -p` process (like CC's Haiku judge)."""
    condition = state["condition"]
    evidence = conversation_evidence()
    progress = read_progress()
    prompt = (
        "You are a strict goal-completion evaluator (the same role as the /goal evaluator in Claude Code). "
        "An autonomous coding agent is working in this project and claims progress toward a goal. "
        "Decide whether the completion condition is demonstrably met RIGHT NOW.\n\n"
        "COMPLETION CONDITION:\n%s\n\n"
        "RECENT CONVERSATION (may be incomplete):\n%s\n\n"
        "AGENT'S PROGRESS NOTES:\n%s\n\n"
        "You may use read-only tools (read/grep/glob) on this project to verify claims yourself; "
        "prefer verifying over trusting claims. Do NOT modify anything.\n"
        "Reply with ONLY a JSON object on the last line, no markdown fence:\n"
        '{"met": true|false, "reason": "<one short sentence>"}'
    ) % (condition, evidence or "(unavailable)", progress or "(none)")

    devin = None
    try:
        import shutil
        devin = shutil.which("devin")
    except Exception:
        pass
    cmd = [devin or "devin", "-p", prompt, "--model", state.get("evaluator_model") or DEFAULT_EVAL_MODEL]
    env = dict(os.environ)
    env["DEVIN_GOAL_EVAL"] = "1"   # recursion guard: evaluator session's own hooks no-op
    try:
        p = subprocess.run(cmd, cwd=project_dir(), env=env, timeout=EVAL_TIMEOUT,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out = (p.stdout or b"").decode("utf-8", "replace")
        verdict = parse_verdict(out)
        if verdict is None:
            return None, "evaluator returned no parsable verdict"
        return bool(verdict.get("met")), str(verdict.get("reason") or "")[:500]
    except subprocess.TimeoutExpired:
        return None, "evaluator timed out after %ss" % EVAL_TIMEOUT
    except Exception as e:
        return None, "evaluator failed: %s" % e

def parse_verdict(text):
    """Find the last JSON object containing a "met" key."""
    candidates = re.findall(r"\{[^{}]*\"met\"[^{}]*\}", text)
    for cand in reversed(candidates):
        try:
            return json.loads(cand)
        except Exception:
            continue
    return None

# ---------------------------------------------------------------- handlers

def handle_stop(payload):
    state = load_state()
    if not state or state.get("status") != "active":
        return 0

    turns = int(state.get("turns") or 0) + 1
    state["turns"] = turns
    max_turns = int(state.get("max_turns") or DEFAULT_MAX_TURNS)
    started_ts = float(state.get("resumed_ts") or state.get("set_at_ts") or time.time())
    elapsed = elapsed_str(started_ts)
    max_minutes = state.get("max_minutes")

    # hard bounds
    if turns > max_turns:
        state["status"] = "expired"
        state["last_reason"] = "turn limit reached (%d turns)" % max_turns
        save_state(state)
        return 0
    if max_minutes and (time.time() - started_ts) > float(max_minutes) * 60:
        state["status"] = "expired"
        state["last_reason"] = "time limit reached (%s minutes)" % max_minutes
        save_state(state)
        return 0

    # evaluate
    if state.get("check"):
        met, reason = run_check(state)
    else:
        met, reason = llm_evaluate(state)
        if met is None:  # evaluator infrastructure failure
            fails = int(state.get("eval_failures") or 0) + 1
            state["eval_failures"] = fails
            if fails >= MAX_EVAL_FAILURES:
                state["status"] = "expired"
                state["last_reason"] = "evaluator failed %d times: %s" % (fails, reason)
                save_state(state)
                return 0
            state["last_reason"] = reason
            save_state(state)
            block(
                "GOAL ACTIVE (turn %d/%d, %s). The independent evaluator errored (%s), so completion "
                "could not be confirmed. Condition: %s\n"
                "Keep working. Verify the condition yourself with concrete commands and show the output."
                % (turns, max_turns, elapsed, reason, state["condition"])
            )
            return 0
        state["eval_failures"] = 0

    state["last_reason"] = reason
    if met:
        state["status"] = "achieved"
        state["achieved_at"] = now_iso()
        state["elapsed"] = elapsed
        save_state(state)
        return 0

    save_state(state)
    block(
        "\u25ce GOAL ACTIVE \u2014 turn %d/%d, elapsed %s\n"
        "Condition: %s\n"
        "Evaluator verdict: NOT MET \u2014 %s\n\n"
        "Instructions:\n"
        "1. Continue working toward the condition autonomously; do not wait for user input.\n"
        "2. Prove completion by running verifiable commands and showing their output.\n"
        "3. Append a one-line progress note to .devin/goal-progress.md.\n"
        "4. Only if the goal is truly impossible or unsafe: set \"status\": \"cleared\" in "
        ".devin/goal.local.json and clearly explain to the user why you stopped.\n"
        "(The user can stop this loop anytime with /goal clear)"
        % (turns, max_turns, elapsed, state["condition"], reason)
    )
    return 0

def handle_session_start(payload):
    state = load_state()
    if not state or state.get("status") != "active":
        return 0
    source = str(payload.get("source") or "").lower()
    if any(s in source for s in RESUME_SOURCES):
        # CC parity: condition carries over; turn count and timer reset on resume
        state["turns"] = 0
        state["resumed_ts"] = time.time()
        state["resumed_at"] = now_iso()
        state["eval_failures"] = 0
    else:
        # fresh conversation: active goals do not leak into it
        state["status"] = "stale"
        state["last_reason"] = "session ended before the goal was met (new session started)"
    save_state(state)
    return 0

def main():
    if os.environ.get("DEVIN_GOAL_EVAL") == "1":
        return 0  # we are inside the evaluator's own session
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}
    event = payload.get("hook_event_name") or (sys.argv[1] if len(sys.argv) > 1 else "")
    if str(event).lower().replace("-", "").replace("_", "") == "sessionstart":
        return handle_session_start(payload)
    return handle_stop(payload)

if __name__ == "__main__":
    sys.exit(main())
