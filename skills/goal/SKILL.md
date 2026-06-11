---
name: goal
description: Keep working toward a goal until a completion condition is met (port of Claude Code /goal). Set with `/goal <condition>`, check with `/goal`, clear with `/goal clear`. After each turn an independent evaluator checks the condition; if unmet, the agent is forced to continue.
argument-hint: "[condition | clear | <empty for status>]"
---

You are executing the `/goal` command (a port of Claude Code's `/goal`,
https://code.claude.com/docs/en/goal). A globally registered Stop hook
(`goal_hook.py`, installed by slash-goal-for-devin) independently evaluates the
goal after every turn and blocks you from stopping until the condition is met,
the goal is cleared, or a turn/time limit is hit.

State file: `<workspace root>/.devin/goal.local.json`
Progress file: `<workspace root>/.devin/goal-progress.md`

Arguments given: `$ARGUMENTS`

Decide the subcommand from the arguments:

## 1. No arguments → STATUS

Read `.devin/goal.local.json`. If it does not exist, say "No goal has been set
in this project." Otherwise report concisely:

- Condition
- Status (`active` / `achieved` / `cleared` / `expired` / `stale`)
- Turns evaluated (`turns`, of `max_turns`)
- When it was set (`set_at`) and elapsed time / `elapsed` if achieved
- Verification mode: the `check` command if present, otherwise "LLM evaluator (<evaluator_model>)"
- The evaluator's most recent reason (`last_reason`)

Note: unlike Claude Code, per-goal token spend is not tracked.

## 2. Arguments are exactly one of `clear`, `stop`, `off`, `reset`, `none`, `cancel` → CLEAR

If the state file exists and `status` is `active`, set `"status": "cleared"`
(keep the rest of the file for history) and confirm: condition + turns used +
elapsed time. If no active goal, say so. Do not delete the file.

## 3. Anything else → SET A GOAL

The full argument text is the completion condition (max 4000 chars). If a goal
is already active, the new one replaces it. Steps:

1. **Derive a deterministic check (strongly preferred).** If the condition can
   be verified by a non-interactive shell command that exits 0 iff the
   condition holds (tests pass, build succeeds, file exists/contains X, lint
   clean...), construct that command. Rules:
   - Must run on this OS (on Windows it runs via `cmd.exe`, on macOS/Linux via
     the default shell; prefer portable `python -c "..."` one-liners when
     practical).
   - Must be read-only / side-effect free and reasonably fast.
   - Verify the project actually has the referenced scripts/tools before using
     them (e.g. check package.json scripts).
   - If the condition is subjective or not command-checkable, omit `check` —
     the hook will then use an independent LLM evaluator (`devin -p`, model
     `swe` by default), which reads recent conversation + progress notes and
     may inspect project files read-only.
2. **Parse bounds** from the condition text: "stop after N turns" → `max_turns: N`
   (default 30); "within N minutes" → `max_minutes: N`. Keep the clause in the
   condition text too.
3. **Write the state file** `.devin/goal.local.json` (create `.devin/` if
   needed) — use a python one-liner or write the file directly:

```json
{
  "version": 1,
  "condition": "<condition text verbatim>",
  "check": "<command or omit this key entirely>",
  "check_timeout": 300,
  "evaluator_model": "swe",
  "max_turns": 30,
  "status": "active",
  "set_at": "<ISO local time>",
  "set_at_ts": <epoch seconds>,
  "turns": 0,
  "eval_failures": 0,
  "last_reason": null
}
```

4. **Initialize the progress file** `.devin/goal-progress.md` with a heading
   line containing the condition. If the project is a git repo and these two
   paths are not ignored, mention (once) that the user may want to add
   `.devin/goal.local.json` and `.devin/goal-progress.md` to `.gitignore`.
5. **Confirm briefly** to the user: the condition, the verification mode
   (check command or LLM evaluator), `max_turns`, and that `/goal clear` stops
   the loop / `/goal` shows status.
6. **Start working toward the condition immediately in this same turn** — the
   condition itself is your directive. Do not wait for another prompt.

## While a goal is active (every turn)

- Work autonomously; do not ask the user questions unless truly blocked.
- Before finishing a turn, run the verification (the `check` command if one
  exists) and show its output — the evaluator can only trust what is
  demonstrated.
- Append one short line to `.devin/goal-progress.md`: `- turn <n>: <what was done / what remains>`.
- If the goal turns out to be impossible, unsafe, or based on a wrong
  assumption: set `"status": "cleared"` in the state file and clearly explain
  to the user why you stopped.

## Integrity rules (IMPORTANT)

- **NEVER set `"status": "achieved"` yourself.** Completion is decided
  exclusively by the independent Stop-hook evaluator — that is the whole point
  of /goal. The only statuses you may ever write are `"active"` (when setting
  a goal) and `"cleared"` (on /goal clear, or when the goal is impossible).
- Do not edit `turns`, `last_reason`, `eval_failures`, or weaken the `check`
  command after the goal is set. Simply end your turn when you believe the
  condition holds — the hook will verify and either let the session stop or
  send you back to work.
