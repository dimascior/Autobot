"""Where the running organization's own code comes from, and how a fix to it
takes effect (design addendum §22.8, DEC-34 and DEC-38).

A fix to a repository the organization works on is in effect once its work
is accepted and published. A fix to THIS repository's own code is in
effect only once the running driver runs it: a driver started before the
fix keeps its old code. DEC-38 (OPEN-23, option (a)): the driver restarts
itself into the published revision at a quiet point, after the new
revision passes a start-up self-check; on a failed check it keeps the old
revision and the failure is named.

The restart needs a checkout the driver may move: the operator's one-time
setup is a clean checkout of the published ref (a detached git worktree)
that the driver runs from, with ``[deployment] self_update = true``. A
working tree with uncommitted changes is never moved: the fix then takes
effect at the next start of a driver that runs it, and the problem says
so.

Every git call here is read-only except ``checkout_detached``, which the
driver makes only in the deployment checkout it runs from, only when that
checkout is clean, and only to a commit the canonical ref already holds.
"""

import os
import subprocess
import sys
from pathlib import Path

# What the start-up self-check imports: the driver's own entry points and
# the authority plane it binds to.
SELF_CHECK_MODULES = ("intelligence.cli", "intelligence.driver",
                      "intelligence.problems", "autobot.sequencer")


def code_root():
    """The checkout the running ``intelligence`` package was loaded from:
    the directory holding ``src/``."""
    return Path(__file__).resolve().parents[2]


def _git(root, args, timeout=60):
    """Run one git command in ``root``. Returns (returncode, stdout,
    stderr), or (None, "", why) when git cannot be run at all.
    ``safe.directory`` is given per call, never written to any config."""
    cmd = ["git", "-c", "safe.directory=*", "-C", str(root)] + list(args)
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "", "%s: %s" % (type(exc).__name__, exc)
    return (proc.returncode,
            proc.stdout.decode("utf-8", "replace").strip(),
            proc.stderr.decode("utf-8", "replace").strip())


def revision(root):
    """The commit ``root``'s HEAD is at, or None outside a git checkout."""
    if root is None:
        return None
    code, out, _err = _git(root, ["rev-parse", "HEAD"])
    return out if code == 0 and out else None


def ref_commit(root, ref):
    """The commit ``ref`` names in ``root``'s repository, or None."""
    if root is None or not ref:
        return None
    code, out, _err = _git(root, ["rev-parse", "--verify", "-q",
                                  ref + "^{commit}"])
    return out if code == 0 and out else None


def common_dir(root):
    """The repository's shared git directory (the same for every worktree
    of one repository), resolved, or None."""
    if root is None:
        return None
    code, out, _err = _git(root, ["rev-parse", "--git-common-dir"])
    if code != 0 or not out:
        return None
    path = Path(out)
    if not path.is_absolute():
        path = Path(root) / path
    try:
        return path.resolve()
    except OSError:
        return path


def same_repository(a, b):
    """Whether two checkouts belong to one repository."""
    first, second = common_dir(a), common_dir(b)
    return first is not None and first == second


def is_ancestor(commit, of, root):
    """Whether ``commit`` is ``of`` or one of its ancestors in ``root``'s
    repository."""
    if not (commit and of and root):
        return False
    if commit == of:
        return True
    code, _out, _err = _git(root, ["merge-base", "--is-ancestor",
                                   commit, of])
    return code == 0


def clean(root):
    """Whether ``root`` has no uncommitted change to a tracked file."""
    code, out, _err = _git(root, ["status", "--porcelain",
                                  "--untracked-files=no"])
    return code == 0 and not out


def checkout_detached(root, commit):
    """Move a clean deployment checkout to ``commit`` (detached). Returns
    (ok, words)."""
    code, out, err = _git(root, ["checkout", "--detach", "--quiet", commit],
                          timeout=300)
    if code == 0:
        return True, out
    return False, err or out or "git checkout failed"


def code_env(root, base=None):
    """The environment a fresh interpreter needs to run ``root``'s code:
    its ``src`` first on PYTHONPATH (work order 5, section 11: a restarted
    driver imports the deployed code, never another copy)."""
    env = dict(os.environ if base is None else base)
    src = str(Path(root) / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"]
                               if env.get("PYTHONPATH") else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def self_check(root, python=None, timeout=300, tests=None):
    """The start-up self-check (DEC-38): a fresh interpreter imports the
    driver's entry points from ``root``'s ``src``; with ``tests`` (work
    order 5), the tests the fix carries must also pass there. Returns
    (ok, words)."""
    python = python or sys.executable
    env = code_env(root)
    code = "import %s" % ", ".join(SELF_CHECK_MODULES)
    try:
        proc = subprocess.run([python, "-c", code], cwd=str(root), env=env,
                              stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, "%s: %s" % (type(exc).__name__, exc)
    words = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not tests:
        return proc.returncode == 0, words[-2000:]
    ok, words, _summary = run_tests(root, tests, python=python)
    return ok, words


def changed_tests(root, old, new):
    """The test files the commits from ``old`` to ``new`` add or change
    (``test_*.py``, wherever they lie): what a published fix says it is
    checked by. The organization's own delegation lets its work change
    ``docs``, ``src/autobot`` and ``src/intelligence``, so a fix it makes
    carries its tests beside the code (C16)."""
    if not (old and new):
        return []
    code, out, _err = _git(root, ["diff", "--name-only", "--no-renames",
                                  "--diff-filter=AM", old, new])
    if code != 0:
        return []
    return sorted(p for p in out.splitlines()
                  if p.endswith(".py") and
                  p.rsplit("/", 1)[-1].startswith("test_"))


def run_tests(root, tests, python=None, timeout=1200):
    """Run ``tests`` (paths relative to ``root``) with ``root``'s own code.
    Returns (ok, words, summary): whether every test passed, the output's
    tail, and pytest's last summary line."""
    python = python or sys.executable
    if not tests:
        return False, "no tests to run", ""
    cmd = [python, "-m", "pytest", "-q", "-p", "no:cacheprovider",
           "--tb=short"] + list(tests)
    try:
        proc = subprocess.run(cmd, cwd=str(root), env=code_env(root),
                              stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, "%s: %s" % (type(exc).__name__, exc), ""
    words = proc.stdout.decode("utf-8", "replace").strip()
    lines = [l for l in words.splitlines() if l.strip()]
    summary = lines[-1].strip("= ") if lines else ""
    return proc.returncode == 0, words[-2000:], summary


# The engineer command's flags that start NEW intent; a restart resumes,
# so they are left out of the restarted command line.
_INTENT_FLAGS = ("--objective", "--objective-id", "--constraint",
                 "--realization",
                 "--max-contracts", "--max-attempts",
                 "--max-outside-specialists", "--max-repairs",
                 "--max-retention-decisions",
                 # Work order 6: your word is recorded once, by the launch
                 # you gave it to; a restart never repeats it. A review
                 # policy is declared with its objective.
                 "--operator-word", "--review-policy")
# Flags followed by any number of values (work order 6: the sequences your
# publication word names).
_LIST_INTENT_FLAGS = ("--authorize-publication",)


def resume_argv(argv, python=None, report_suffix=None):
    """The command line that restarts the driver as a resume of ``argv``
    (the CLI's own arguments, without the program name): the same
    subcommand and run controls, without the flags that start new intent,
    through ``python -m intelligence.cli``.

    Work order 5, section 11: ``--report`` is a run control, so the resumed
    run writes its own closing record. With ``report_suffix`` it goes
    beside the first one (``closing.json`` becomes
    ``closing-after-<suffix>.json``), which the first launch wrote at its
    restart."""
    out = []
    skip = False
    rename = False
    in_list = False
    for arg in list(argv):
        if in_list:
            if not arg.startswith("--"):
                continue
            in_list = False
        if skip:
            skip = False
            continue
        if rename:
            rename = False
            out.append(_after(arg, report_suffix))
            continue
        name = arg.split("=", 1)[0]
        if name in _LIST_INTENT_FLAGS:
            in_list = "=" not in arg
            continue
        if name in _INTENT_FLAGS:
            skip = "=" not in arg
            continue
        if name == "--report" and report_suffix:
            if "=" in arg:
                out.append("--report=" + _after(arg.split("=", 1)[1],
                                                report_suffix))
            else:
                out.append(arg)
                rename = True
            continue
        out.append(arg)
    return [python or sys.executable, "-m", "intelligence.cli"] + out


def _after(path, suffix):
    stem, dot, ext = path.rpartition(".")
    if not dot or "/" in ext or "\\" in ext:
        return "%s-after-%s" % (path, suffix)
    return "%s-after-%s.%s" % (stem, suffix, ext)
