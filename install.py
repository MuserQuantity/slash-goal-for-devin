#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Installer for slash-goal-for-devin: a port of Claude Code's /goal to Devin CLI.

  python install.py              install or update (idempotent)
  python install.py --uninstall  remove hooks + files (per-project goal state is kept)
  python install.py --yes        no prompts (assume yes)
  python install.py --add-sh-path  (Windows) auto-add Git's sh.exe dir to user PATH if needed

What it does:
  1. Copies hooks/goal_hook.py  -> <devin global dir>/hooks/goal_hook.py
  2. Copies skills/goal/SKILL.md -> <devin global dir>/skills/goal/SKILL.md
  3. Registers Stop + SessionStart hooks in <devin global dir>/config.json
     (existing unrelated hooks are preserved; re-running updates our entries)
  4. Checks prerequisites: devin, python, and `sh` on PATH (Devin runs hook
     commands via `sh -c`; on Windows this usually comes from Git for Windows)

Devin global dir: %APPDATA%\\devin on Windows, ~/.config/devin elsewhere.
"""
import argparse
import json
import os
import shutil
import sys
import time

IS_WIN = os.name == "nt"
MARKER = "goal_hook.py"
REPO = os.path.dirname(os.path.abspath(__file__))


def devin_dir():
    if IS_WIN:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            sys.exit("error: APPDATA is not set")
        return os.path.join(appdata, "devin")
    return os.path.join(os.path.expanduser("~"), ".config", "devin")


def python_cmd():
    for name in (("python", "python3") if IS_WIN else ("python3", "python")):
        if shutil.which(name):
            return name
    return "python"


def sh_path_for_command(p):
    return str(p).replace("\\", "/")


def hook_entries(hook_file):
    py = python_cmd()
    path = sh_path_for_command(hook_file)
    return {
        "Stop": {
            "matcher": "",
            "hooks": [{"type": "command", "command": '%s "%s" stop' % (py, path), "timeout": 600}],
        },
        "SessionStart": {
            "matcher": "",
            "hooks": [{"type": "command", "command": '%s "%s" session-start' % (py, path), "timeout": 30}],
        },
    }


def strip_our_entries(hooks_cfg):
    """Remove any hook command referencing goal_hook.py. Returns the cleaned dict."""
    for event in list(hooks_cfg.keys()):
        groups = hooks_cfg.get(event) or []
        for group in groups:
            group["hooks"] = [h for h in (group.get("hooks") or []) if MARKER not in (h.get("command") or "")]
        groups = [g for g in groups if g.get("hooks")]
        if groups:
            hooks_cfg[event] = groups
        else:
            hooks_cfg.pop(event, None)
    return hooks_cfg


def load_config(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        sys.exit("error: cannot parse %s (%s) — fix or move it, then re-run" % (path, e))


def save_config(path, cfg):
    if os.path.exists(path):
        backup = path + ".bak-goal-" + time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, backup)
        print("  config backup: %s" % backup)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")


def find_git_sh_dir():
    """Locate the directory containing sh.exe from a Git for Windows install."""
    git = shutil.which("git")
    roots = []
    if git:  # <root>/cmd/git.exe or <root>/bin/git.exe
        roots.append(os.path.dirname(os.path.dirname(git)))
    roots += [r"C:\Program Files\Git", r"C:\Program Files (x86)\Git"]
    for root in roots:
        for sub in ("bin", os.path.join("usr", "bin")):
            d = os.path.join(root, sub)
            if os.path.isfile(os.path.join(d, "sh.exe")):
                return d
    return None


def add_to_user_path(directory):
    import winreg
    import ctypes

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            current, vtype = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, vtype = "", winreg.REG_EXPAND_SZ
        parts = [p for p in current.split(";") if p]
        if any(os.path.normcase(p) == os.path.normcase(directory) for p in parts):
            return False
        winreg.SetValueEx(key, "Path", 0, vtype, current.rstrip(";") + ";" + directory)
    # Tell running shells the environment changed
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 0x0002, 5000, None)
    return True


def check_sh(args):
    if shutil.which("sh"):
        print("  [ok] sh found on PATH")
        return
    if not IS_WIN:
        print("  [!!] `sh` not found on PATH — Devin cannot run hooks without it.")
        return
    git_dir = find_git_sh_dir()
    if not git_dir:
        print("  [!!] `sh` not found and Git for Windows was not located.")
        print("       Install Git for Windows, then add its `bin` directory to PATH and re-run.")
        return
    print("  [!!] `sh` is not on PATH (Devin runs hook commands via `sh -c`).")
    print("       Found one at: %s" % git_dir)
    ok = args.add_sh_path or args.yes
    if not ok:
        ok = input("       Add it to your user PATH? [y/N] ").strip().lower() in ("y", "yes")
    if ok:
        if add_to_user_path(git_dir):
            print("  [ok] added %s to user PATH — takes effect in NEW terminals only" % git_dir)
        else:
            print("  [ok] already in user PATH (open a new terminal)")
    else:
        print("       Skipped. Hooks will silently not run until `sh` is on PATH.")


def install(args):
    base = devin_dir()
    hook_dst = os.path.join(base, "hooks", "goal_hook.py")
    skill_dst = os.path.join(base, "skills", "goal", "SKILL.md")
    config_path = os.path.join(base, "config.json")

    print("Installing slash-goal-for-devin -> %s" % base)

    for src, dst in (
        (os.path.join(REPO, "hooks", "goal_hook.py"), hook_dst),
        (os.path.join(REPO, "skills", "goal", "SKILL.md"), skill_dst),
    ):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        print("  copied %s" % dst)

    cfg = load_config(config_path)
    hooks_cfg = strip_our_entries(cfg.get("hooks") or {})
    for event, entry in hook_entries(hook_dst).items():
        hooks_cfg.setdefault(event, []).append(entry)
    cfg["hooks"] = hooks_cfg
    save_config(config_path, cfg)
    print("  registered Stop + SessionStart hooks in %s" % config_path)

    print("Checking prerequisites:")
    print("  [%s] devin CLI" % ("ok" if shutil.which("devin") else "!!"))
    print("  [ok] python: %s" % python_cmd())
    check_sh(args)

    print("\nDone. Notes:")
    print("  - Hooks only load in TRUSTED workspaces (open `devin` there once and accept the dialog).")
    print("  - Try it:  devin -p \"/goal the file hello.txt exists and contains hello\"")
    print("  - Status: /goal    Stop early: /goal clear")


def uninstall(args):
    base = devin_dir()
    config_path = os.path.join(base, "config.json")
    cfg = load_config(config_path)
    if cfg.get("hooks"):
        cfg["hooks"] = strip_our_entries(cfg["hooks"])
        if not cfg["hooks"]:
            cfg.pop("hooks")
        save_config(config_path, cfg)
        print("  removed goal hooks from %s" % config_path)

    for p in (os.path.join(base, "hooks", "goal_hook.py"),
              os.path.join(base, "skills", "goal", "SKILL.md"),
              os.path.join(base, "skills", "goal", "README.md")):
        if os.path.exists(p):
            os.remove(p)
            print("  removed %s" % p)
    for d in (os.path.join(base, "skills", "goal"), os.path.join(base, "hooks")):
        try:
            os.rmdir(d)
        except OSError:
            pass
    print("Uninstalled. Per-project files (.devin/goal.local.json, .devin/goal-progress.md) were kept.")


def main():
    ap = argparse.ArgumentParser(description="Install /goal for Devin CLI")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--yes", "-y", action="store_true", help="assume yes for prompts")
    ap.add_argument("--add-sh-path", action="store_true",
                    help="(Windows) add Git's sh.exe dir to user PATH if sh is missing")
    args = ap.parse_args()
    if args.uninstall:
        uninstall(args)
    else:
        install(args)


if __name__ == "__main__":
    main()
