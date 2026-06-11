# slash-goal-for-devin

A port of Claude Code's [`/goal`](https://code.claude.com/docs/en/goal) to
[Devin CLI](https://docs.devin.ai/cli): set a completion condition and the
agent keeps working across turns — without you prompting each step — until an
**independent evaluator** confirms the condition is met.

```
/goal all tests in test/auth pass and the lint step is clean
```

After each turn a Stop hook evaluates the condition. If unmet, the stop is
blocked and the evaluator's reason becomes the directive for the next turn.
The goal clears automatically once the condition holds.

```
◎ turn 1  agent edits code, runs tests → 3 failing
   hook: NOT MET (3 tests failing) → forced to continue
◎ turn 2  agent fixes the failures, reruns → all pass
   hook: check command exited 0 → goal achieved, session stops
```

## Install

Requirements: Devin CLI, Python 3, and `sh` on PATH (Devin executes hook
commands via `sh -c`; on Windows this comes from Git for Windows — the
installer can set it up).

```bash
git clone https://github.com/MuserQuantity/slash-goal-for-devin.git
cd slash-goal-for-devin
python install.py            # add --yes / --add-sh-path for unattended setup
```

This installs into Devin's global config dir (`%APPDATA%\devin` on Windows,
`~/.config/devin` elsewhere):

| File | Purpose |
| --- | --- |
| `skills/goal/SKILL.md` | the `/goal` slash command |
| `hooks/goal_hook.py` | Stop + SessionStart hook (the evaluator loop) |
| `config.json` → `"hooks"` | hook registration (existing hooks preserved; re-run to update) |

Then open `devin` once in each project you want to use it in and accept the
**workspace trust** dialog — hooks only load in trusted workspaces.

Verify with `python tests/smoke_test.py` (offline, no LLM calls) and `/hooks`
inside a session. Uninstall with `python install.py --uninstall`.

## Usage

```
/goal <condition>     set a goal and start working immediately
/goal                 status: condition, turns, elapsed, last verdict
/goal clear           stop early (aliases: stop / off / reset / none / cancel)
```

Non-interactive — runs the loop to completion in one invocation:

```bash
devin -p "/goal CHANGELOG.md has an entry for every commit this week"
devin --permission-mode bypass -p "/goal ..."   # unattended: auto-approve tool calls too
```

Write conditions with **one measurable end state** and **a stated check**,
e.g. `npm test exits 0 and git status is clean`. Add `stop after N turns` to
change the turn budget (default 30).

## How it works

```
/goal <condition>
   └─ goal skill writes <project>/.devin/goal.local.json (status: active)
      and starts working toward the condition in the same turn

agent finishes a turn ──▶ Stop hook (goal_hook.py)
   ├─ no active goal ──▶ session stops normally
   ├─ deterministic check command exits 0? ──▶ status: achieved, stop
   ├─ otherwise LLM evaluator: spawns `devin -p --model swe` which judges
   │  recent transcript + progress notes (may read project files read-only)
   └─ NOT MET ──▶ {"decision":"block","reason":...} forces the next turn
```

Two evaluation modes, chosen automatically when the goal is set:

1. **Deterministic check (preferred)** — the skill derives a shell command
   that exits 0 iff the condition holds. The hook runs it independently every
   turn. Zero LLM cost, and stronger than Claude Code's transcript-based
   judging because the check actually executes.
2. **LLM evaluator** — for subjective conditions. An independent `devin -p`
   session (default model `swe`, configurable via `evaluator_model` in the
   state file) returns `{"met": ..., "reason": ...}`. Costs a small amount of
   quota per turn.

A goal ends as `achieved`, `cleared` (`/goal clear`), or `expired` (turn/time
limit, or two consecutive evaluator failures). The worker agent is instructed
never to mark `achieved` itself — completion is decided only by the hook.

### Lifecycle (Claude Code parity)

- Setting a goal starts work immediately; the condition is the directive.
- Fresh sessions mark leftover `active` goals as `stale` — goals don't leak
  into new conversations.
- Resumed sessions (`devin -c` / `devin -r`) keep the goal; turn counter and
  timer reset.
- Bound a goal with `stop after N turns` (default 30) or `within N minutes`.

### State file

`<project>/.devin/goal.local.json` (consider gitignoring it together with
`goal-progress.md`):

```json
{
  "condition": "all tests in test/auth pass",
  "check": "npm test --prefix . -- test/auth",
  "check_timeout": 300,
  "evaluator_model": "swe",
  "max_turns": 30,
  "status": "active",
  "turns": 3,
  "last_reason": "2 tests still failing"
}
```

Deleting this file kills a runaway loop instantly.

## Differences from Claude Code `/goal`

- Per-goal token spend is not tracked (not exposed to hooks).
- Goal state is per **project**, not per session — don't run two goal
  sessions concurrently in the same project.
- The deterministic-check mode is an addition; CC always uses the LLM judge.
- `/clear` equivalence: any new session invalidates a leftover active goal.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Hooks never fire | Workspace not trusted → open `devin` interactively, accept trust dialog |
| `Failed to spawn command: program not found` in `%APPDATA%\devin\cli\logs\*.log` | `sh` not on PATH → re-run `python install.py --add-sh-path` (Windows), open a new terminal |
| `/goal` unknown | `devin skills list` should show `goal`; re-run installer |
| Loop won't stop | `/goal clear`, or delete `.devin/goal.local.json` |
| Evaluator always fails | Check `devin` works standalone; see `eval_failures` in the state file — after 2 consecutive failures the goal expires |

## License

MIT
