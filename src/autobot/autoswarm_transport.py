"""Production AutoSwarm Transport (Phase B: replaces FakeTransport).

Launches specialist sessions through the AutoSwarm CLI with the
Sequencer's call_id as the idempotency key. Evidence is read directly
from AutoSwarm's durable call records and the Helios evidence tree —
the adapter never manufactures evidence or rewrites provider-owned bytes.

Evidence families and their actual locations:
    obj-11  AutoSwarm's own result.json or handle.json (producer: autoswarm)
    obj-12  Individual Helios decision files at
            <gate_root>/evidence/integrity/sessions/<session_id>/commands/
            Each file is a separate witness entry with its original bytes.
    obj-13  Provider's native session transcript (producer: agent_clis).
            NOT AutoSwarm's stdout.log pipe capture — that is a runner
            observation, not a provider-native export. obj-13 requires a
            provider-specific exporter or session export file.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .transport import Transport, normalize_outcome
from .witnesses import WITNESS_KINDS


# Claude Code names a session's transcript folder after the session's
# working directory with EVERY character outside A-Z, a-z and 0-9 turned
# into a dash: C:\Users\me\repo\autobot-wt-w5c7q_sl becomes
# C--Users-me-repo-autobot-wt-w5c7q-sl. Worktree names come from
# tempfile.mkdtemp, whose suffixes may hold "_" (and may end in one).
_CLAUDE_PROJECT_UNSAFE = re.compile(r"[^A-Za-z0-9]")


def claude_project_slug(workspace):
    """The ~/.claude/projects folder name Claude Code uses for a session
    whose working directory is ``workspace``."""
    return _CLAUDE_PROJECT_UNSAFE.sub("-", workspace)


def _read_json(path):
    try:
        with open(str(path), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return None


class AutoSwarmTransport(Transport):
    """Transport over real AutoSwarm sessions.

    ``store`` is Autobot's content-addressed store (for resolving the
    frozen PromptProjection at launch time).

    ``autoswarm_home`` is the AutoSwarm records root ($AUTOSWARM_HOME).

    ``workspace`` is the working directory passed to AutoSwarm for
    every specialist session.

    ``gate_root`` is the Helios .command-gate directory whose evidence
    tree contains the specialist's governance records. When None,
    obj-12 collection is skipped (the evidence is not available).

    ``session_export_dir`` is a directory of provider session records
    named ``<session_id>.session.json`` or ``*<session_id>.jsonl[.zst]``.

    ``codex_sessions_root`` is the Codex CLI's native sessions directory
    (typically ``~/.codex/sessions/``). When set, the transport searches
    it for a file whose name contains the session UUID. Compressed records
    are admitted as-is; the recognizer decompresses for fact extraction.

    Without either, obj-13 collection is skipped.

    ``autoswarm_argv`` is the CLI invocation (default: the uv-tool
    installed autoswarm)."""

    # The name prefix of every isolated worktree this transport creates.
    WORKTREE_PREFIX = "autobot-wt-"
    # Where the accepted results a call's work depends on are placed
    # inside its isolated worktree (never tracked: see _exclude_inputs).
    INPUTS_DIR = (".autobot", "inputs")
    # A session's mail (PROP-39): its inbox, written by Autobot only, and
    # its outbox, written by the session only; collected files move to
    # the outbox's sent folder. Both are under the git-excluded .autobot/.
    INBOX_DIR = (".autobot", "inbox")
    OUTBOX_DIR = (".autobot", "outbox")
    SENT_DIR = "sent"
    HANDOFF_CONTEXT_START = "AUTOSWARM_HANDOFF_CONTEXT_V1"
    HANDOFF_CONTEXT_END = "END_AUTOSWARM_HANDOFF_CONTEXT_V1"
    HANDOFF_CONTEXT_SCHEMA = "autobot.codex_handoff.v1"

    def __init__(self, store, autoswarm_home, workspace, *,
                 gate_root=None, session_export_dir=None,
                 codex_sessions_root=None,
                 autoswarm_argv=None):
        self._staged = {}
        self._mail_staged = {}
        self._session = {}
        self._store = store
        self._home = Path(autoswarm_home)
        self._workspace = Path(workspace)
        self._gate_root = Path(gate_root) if gate_root else None
        self._session_export_dir = (
            Path(session_export_dir) if session_export_dir else None)
        self._codex_sessions_root = (
            Path(codex_sessions_root) if codex_sessions_root else None)
        self._argv = autoswarm_argv or [
            sys.executable, "-m", "autoswarm"]

    def _call_dir(self, call_id):
        return self._home / "calls" / call_id

    @staticmethod
    def _is_codex(provider):
        return str(provider).casefold() == "codex"

    def _codex_handoff_prompt(self, prompt, *, call_id, provider, role,
                              parent_workspace, execution_worktree,
                              canonical_kind, canonical_address,
                              canonical_bytes):
        """Prepend context that codex-handoff can retain from this session.

        The handoff extractor reads the initial user message from the native
        rollout. This keeps the context session-owned without sidecars or
        provider transcript edits.
        """
        context = {
            "schema": self.HANDOFF_CONTEXT_SCHEMA,
            "correlation": {"autoswarm_call_id": call_id},
            "provider": provider,
            "role": role,
            "parent_workspace": parent_workspace,
            "execution_worktree": execution_worktree,
            "canonical": {
                "kind": canonical_kind,
                "address": canonical_address,
                "canonical_json": canonical_bytes.decode("utf-8"),
            },
        }
        payload = json.dumps(context, sort_keys=True, ensure_ascii=False,
                             indent=2)
        return ("%s\n%s\n%s\n\n%s" % (
            self.HANDOFF_CONTEXT_START, payload,
            self.HANDOFF_CONTEXT_END, prompt))

    def _require_native_session_id(self, info, call_id,
                                    launch_args=None):
        session_id = (info.get("native_session_id")
                      if isinstance(info, dict) else None)
        if isinstance(session_id, str) and session_id.strip():
            return session_id
        session_id = self._wait_for_native_session_id(call_id)
        if isinstance(session_id, str) and session_id.strip():
            return session_id
        diag = self._launch_diagnostic(call_id, info, launch_args)
        raise RuntimeError(
            "AutoSwarm call %s did not return a native session/thread id"
            " (waited %ds for startup record)\n%s" % (
                call_id, self.LAUNCH_WAIT_SECONDS, diag))

    def _launch_diagnostic(self, call_id, info, launch_args):
        import sys
        lines = ["--- launch diagnostic ---"]
        if launch_args:
            safe = [a for a in launch_args if not a.startswith("--input")]
            lines.append("command: autoswarm %s" % " ".join(safe))
        lines.append("cli response: %s" % (
            json.dumps(info, indent=2, default=str)
            if info else "(None)"))
        call_dir = self._call_dir(call_id)
        lines.append("call_dir: %s (exists=%s)" % (
            call_dir, call_dir.is_dir()))
        if call_dir.is_dir():
            for f in sorted(call_dir.iterdir()):
                size = f.stat().st_size if f.is_file() else 0
                lines.append("  %s (%d bytes)" % (f.name, size))
                if f.suffix == ".json" and size < 4096:
                    try:
                        lines.append("    %s" % f.read_text(
                            encoding="utf-8")[:500])
                    except Exception:
                        pass
        else:
            lines.append("  (directory does not exist)")
        lines.append("--- end diagnostic ---")
        msg = "\n".join(lines)
        try:
            sys.stderr.write(msg + "\n")
            sys.stderr.flush()
        except Exception:
            pass
        return msg

    LAUNCH_WAIT_SECONDS = 15
    LAUNCH_POLL_INTERVAL = 1.0

    def _wait_for_native_session_id(self, call_id):
        """Bounded wait for the native session ID in the call directory.

        AutoSwarm writes handle.json when the provider session starts;
        the native_session_id appears there once the session transitions
        from startup to execution. Also check task.json as a fallback."""
        import time
        call_dir = self._call_dir(call_id)
        deadline = time.monotonic() + self.LAUNCH_WAIT_SECONDS
        while time.monotonic() < deadline:
            for name in ("handle.json", "task.json"):
                record = _read_json(call_dir / name)
                if isinstance(record, dict):
                    sid = record.get("native_session_id")
                    if isinstance(sid, str) and sid.strip():
                        return sid
            time.sleep(self.LAUNCH_POLL_INTERVAL)
        return None

    def _cli(self, args, *, stdin_text=None):
        env = dict(os.environ)
        env["AUTOSWARM_HOME"] = str(self._home)
        # AutoSwarm reads and writes its standard streams as UTF-8
        # whatever the platform's locale is; so does this side, or a
        # prompt with a character outside the locale's code page would
        # reach the provider as different bytes than were frozen.
        result = subprocess.run(
            [*self._argv, *args],
            input=stdin_text, capture_output=True, text=True, env=env,
            encoding="utf-8", errors="replace")
        if result.returncode != 0:
            payload = None
            try:
                payload = json.loads(result.stdout)
            except (json.JSONDecodeError, ValueError):
                pass
            if payload and not payload.get("ok"):
                error = payload.get("error", {})
                raise RuntimeError(
                    "autoswarm %s: [%s] %s"
                    % (args[0], error.get("code", "?"),
                       error.get("message", result.stderr)))
            raise RuntimeError(
                "autoswarm %s exited %d: %s"
                % (args[0], result.returncode, result.stderr))
        try:
            data = json.loads(result.stdout).get("data")
        except (json.JSONDecodeError, ValueError):
            data = None
        if data is None:
            import sys
            sys.stderr.write(
                "autoswarm %s: stdout not JSON or missing data key\n"
                "  stdout[:500]: %s\n  stderr[:500]: %s\n"
                % (args[0], result.stdout[:500], result.stderr[:500]))
            sys.stderr.flush()
        return data

    def launch(self, projection_address, provider, role, call_id):
        projection_bytes = self._store.get(projection_address)
        projection = json.loads(projection_bytes)
        prompt = projection["engineering_context"]["guidance"]
        execution_worktree = str(self._workspace)
        if self._is_codex(provider):
            prompt = self._codex_handoff_prompt(
                prompt, call_id=call_id, provider=provider, role=role,
                parent_workspace=str(self._workspace.resolve()),
                execution_worktree=execution_worktree,
                canonical_kind="PromptProjection",
                canonical_address=projection_address,
                canonical_bytes=projection_bytes)
        info = self._cli([
            "run",
            "--agent", provider,
            "--no-parent",
            "--background",
            "--cwd", str(self._workspace),
            "--call-id", call_id,
            "--input", "-"],
            stdin_text=prompt)
        return self._require_native_session_id(info, call_id)

    def launch_manifest(self, manifest_address, manifest, *,
                        manifest_bytes=None):
        """Launch from a canonical ExecutionManifest. Passes the exact
        manifest bytes to AutoSwarm through --manifest so AutoSwarm
        owns validation and persistence in its call directory.
        When ``manifest_bytes`` is the canonical bytes from the builder,
        those exact bytes cross the process boundary."""
        import tempfile
        call_id = manifest["call_id"]
        provider = manifest["provider_assignment"]["provider"]
        if manifest_bytes is None:
            manifest_bytes = json.dumps(
                manifest, sort_keys=True,
                ensure_ascii=False).encode("utf-8")
        manifest_file = Path(tempfile.mktemp(
            prefix="manifest-", suffix=".json",
            dir=str(self._home)))
        manifest_file.write_bytes(manifest_bytes)
        worktree_dir = None
        try:
            projection_bytes = self._store.get(
                manifest["projection_address"])
            projection = json.loads(projection_bytes)
            prompt = projection["engineering_context"]["guidance"]
            model = manifest.get("provider_assignment", {}).get("model")
            workspace = str(self._workspace)
            constraints = manifest.get("constraints", {})
            # SOURCE_MODIFYING work always runs in an isolated worktree at
            # its frozen source revision. READ_ONLY work does too when the
            # manifest carries one: the reader then sees exactly that
            # revision, never whatever a shared checkout's files hold.
            source_rev = constraints.get("source_revision")
            if constraints.get("finalization_class") == "SOURCE_MODIFYING" \
                    and not source_rev:
                source_rev = "refs/heads/main"
            # A relaunch of a call AutoSwarm already holds (a restart
            # between dispatch and adoption) reuses the workspace that
            # call was given; a second worktree is never created for it.
            existing = None
            try:
                existing = _read_json(self._call_dir(call_id) / "task.json")
            except (ValueError, OSError):
                existing = None
            if isinstance(existing, dict) and existing.get("workspace"):
                workspace = str(existing["workspace"])
            elif source_rev:
                import tempfile as _tf
                worktree_dir = Path(_tf.mkdtemp(
                    prefix=self.WORKTREE_PREFIX, dir=str(self._workspace)))
                subprocess.run(
                    ["git", "-C", str(self._workspace), "worktree", "add",
                     "--detach", str(worktree_dir), source_rev],
                    capture_output=True, text=True, check=True)
                workspace = str(worktree_dir)
            execution_worktree = workspace
            # The accepted results this work depends on, staged by the
            # caller, go into the isolated worktree and nowhere else: a
            # shared workspace is never written.
            staged = self._staged.pop(call_id, None)
            if staged and self._is_own_worktree(Path(workspace)):
                self._write_inputs(Path(workspace), staged)
            # Its inbox, the same way: the exact bytes the caller recorded,
            # and an empty outbox beside it.
            mail = self._mail_staged.pop(call_id, None)
            if mail and self._is_own_worktree(Path(workspace)):
                self._write_mail(Path(workspace), mail)
            # The rest of the route — its reasoning effort and its native
            # session arguments (a sandbox mode, an approval policy) — is
            # session configuration the caller staged for this call. The
            # arguments' placeholders are filled from the workspace this
            # session is actually launched in.
            effort, session_args = self._session_config(
                call_id, workspace, provider)
            # What the command line cannot carry goes into the session's
            # project configuration layer (the route's developer
            # instructions).
            session_args = self._place_project_settings(
                provider, session_args, workspace)
            if self._is_codex(provider):
                prompt = self._codex_handoff_prompt(
                    prompt, call_id=call_id, provider=provider,
                    role=manifest["role"],
                    parent_workspace=str(self._workspace.resolve()),
                    execution_worktree=execution_worktree,
                    canonical_kind="ExecutionManifest",
                    canonical_address=manifest_address,
                    canonical_bytes=manifest_bytes)
            args = ["run", "--agent", provider]
            if model:
                args += ["--model", model]
            if effort:
                args += ["--effort", effort]
            for native in session_args:
                args.append("--provider-arg=" + native)
            args += [
                "--no-parent",
                "--background",
                "--cwd", execution_worktree,
                "--call-id", call_id,
                "--manifest", str(manifest_file),
                "--input", "-"]
            info = self._cli(args, stdin_text=prompt)
            _launch_args = list(args)
        finally:
            try:
                manifest_file.unlink()
            except OSError:
                pass
        return self._require_native_session_id(
            info, call_id, launch_args=_launch_args)

    def stage_inputs(self, call_id, files):
        """Accept the ACCEPTED results one call's work depends on, to be
        placed in its isolated worktree when the session is launched.

        ``files`` is a list of (name, bytes). The caller read each one
        from the content store by the address the authority ledger holds
        for an accepted attempt's artifact; this adapter puts those exact
        bytes where the specialist can read them and originates nothing.
        Held in memory until that call's launch."""
        self._staged[call_id] = [(str(name), bytes(data))
                                 for name, data in files]

    # Placeholders a route's native arguments may carry. The command-gate
    # pending directory has two: the path as configured and the path it
    # resolves to (the gate root may sit behind a junction, and a sandbox
    # compares resolved paths). ``{gate_ids}`` is the name of the session's
    # own worktree: the beginning of its command-gate ids, which no other
    # session's ids have (D-TF-99). On 2026-12-03 two reviewers took the id
    # an earlier reviewer had used ("20261203-review-001"); the gate refused
    # every command of both, and neither read the work under review.
    SESSION_PLACEHOLDERS = ("{repo_git}", "{gate_pending}",
                            "{gate_pending_real}", "{workspace}",
                            "{gate_ids}")

    def stage_session(self, call_id, provider_args=(), effort=None,
                      provider=None):
        """Accept the session configuration of the execution route one
        call is dispatched on — the route's reasoning effort and its
        native session arguments — to be passed to the provider when that
        call's session is launched. It configures the session (how deeply
        the model reasons, a sandbox mode, an approval policy); it is no
        part of the manifest or of any contract. ``provider`` names the
        provider the configuration is for: it is applied only to a
        manifest that names the same one. Held in memory until that
        call's launch."""
        self._session[call_id] = {
            "effort": str(effort) if effort else None,
            "args": [str(arg) for arg in provider_args or []],
            "provider": str(provider) if provider else None}

    def _session_config(self, call_id, workspace, provider=None):
        staged = self._session.pop(call_id, None) or {}
        intended = staged.get("provider")
        if intended and provider and intended != provider:
            # One route's sandbox and approval arguments are never handed
            # to another provider's session (F-TF-28).
            raise RuntimeError(
                "the session configuration staged for call %s is for"
                " provider %s; its manifest names %s"
                % (call_id, intended, provider))
        return staged.get("effort"), self._expand_session_args(
            staged.get("args") or [], workspace)

    def probe_route(self, route, prompt, source_rev="refs/heads/main"):
        """Launch one session on an execution route OUTSIDE any attempt:
        a route preflight. The session gets what a production session on
        that route gets — the provider, model, effort and native session
        arguments, an isolated worktree at ``source_rev`` — and no
        manifest, because there is no attempt behind it. Nothing it
        returns is evidence of engineering work. Returns the AutoSwarm
        call id and the worktree; ``release_workspace`` removes the
        worktree."""
        import tempfile
        worktree = Path(tempfile.mkdtemp(
            prefix=self.WORKTREE_PREFIX, dir=str(self._workspace)))
        subprocess.run(
            ["git", "-C", str(self._workspace), "worktree", "add",
             "--detach", str(worktree), source_rev],
            capture_output=True, text=True, check=True)
        args = ["run", "--agent", route["provider"]]
        if route.get("model"):
            args += ["--model", route["model"]]
        if route.get("effort"):
            args += ["--effort", route["effort"]]
        for native in self._place_project_settings(
                route["provider"],
                self._expand_session_args(
                    route.get("provider_args") or [], str(worktree)),
                str(worktree)):
            args.append("--provider-arg=" + native)
        args += ["--no-parent", "--background", "--cwd", str(worktree),
                 "--input", "-"]
        info = self._cli(args, stdin_text=prompt)
        return {"call_id": info["call_id"], "workspace": str(worktree)}

    def probe_result(self, call_id):
        """AutoSwarm's own result record of one call, or None while the
        call has not ended."""
        return _read_json(self._call_dir(call_id) / "result.json")

    def providers(self):
        """Which providers AutoSwarm reports it can launch:
        {provider: bool}."""
        data = self._cli(["agents", "--json"])
        rows = data if isinstance(data, list) else (
            (data.get("agents") or data.get("providers") or [])
            if isinstance(data, dict) else [])
        return {row["provider"]: bool(row.get("available"))
                for row in rows
                if isinstance(row, dict) and row.get("provider")}

    def _expand_session_args(self, staged, workspace):
        values = {
            "{workspace}": str(workspace),
            "{repo_git}": str(self._workspace / ".git")
            if (self._workspace / ".git").is_dir() else None,
            "{gate_pending}": str(self._gate_root / "pending")
            if self._gate_root is not None else None,
            "{gate_pending_real}": os.path.realpath(
                str(self._gate_root / "pending"))
            if self._gate_root is not None else None,
            # A shared workspace's name is shared with other sessions, so
            # it begins no session's own ids.
            "{gate_ids}": Path(workspace).name
            if self._is_own_worktree(Path(workspace)) else None,
        }
        out = []
        previous = None
        for arg in staged:
            # A setting whose value is a TOML basic string ("...") reads a
            # backslash as an escape, and a Windows path is full of them:
            # there a placeholder is filled with its value escaped for
            # that string. Everywhere else (a literal string, a bare
            # argument) the value goes in as it is.
            basic = self._is_basic_string_setting(previous, arg)
            for placeholder in self.SESSION_PLACEHOLDERS:
                if placeholder in arg:
                    value = values.get(placeholder)
                    if value is None:
                        raise RuntimeError(
                            "route argument %r needs %s, which this"
                            " transport has no value for"
                            % (arg[:200], placeholder))
                    if basic:
                        value = json.dumps(value, ensure_ascii=False)[1:-1]
                    arg = arg.replace(placeholder, value)
            out.append(arg)
            previous = arg
        return out

    @staticmethod
    def _is_basic_string_setting(previous, arg):
        """Whether ``arg`` is a provider configuration setting whose value
        is one TOML basic string: it follows ``-c`` or ``--config`` and
        reads ``key="..."``."""
        if previous not in ("-c", "--config"):
            return False
        _key, sep, value = arg.partition("=")
        return bool(sep) and len(value) >= 2 \
            and value.startswith('"') and value.endswith('"')

    def _is_own_worktree(self, path):
        return path.name.startswith(self.WORKTREE_PREFIX) \
            and os.path.normcase(str(path.parent)) == os.path.normcase(
                str(self._workspace)) and path.is_dir()

    # Codex settings a command line cannot carry, and where they go
    # instead. AutoSwarm starts Codex through its launcher script
    # (codex.CMD on Windows), so every native argument passes cmd.exe: a
    # line is capped at 8,191 characters, and outside its own quotes cmd
    # reads <, >, | and & as its own. A route's developer instructions are
    # pages of text with all of them. 2026-11-30, route probe
    # call_a0651ac9...: handed over as `-c developer_instructions="..."`,
    # the launch ended with "The command line is too long." before Codex
    # started. Codex reads the same settings from a project configuration
    # layer, `.codex/config.toml` in the session's working directory (its
    # configuration precedence: command-line overrides, then project
    # files, then the user's own file), so the setting is written there
    # for the session and left off the command line. Codex loads that
    # layer only in a project the operator's Codex configuration trusts.
    PROJECT_LAYER_SETTINGS = ("developer_instructions",)
    PROJECT_LAYER = (".codex", "config.toml")
    PROJECT_LAYER_MARK = ("# Written by Autobot at launch: this session's"
                          " route settings. Not part of the repository.")

    def _place_project_settings(self, provider, args, workspace):
        """Hand a Codex session the settings its command line cannot
        carry: take each ``-c <setting>=<value>`` named in
        ``PROJECT_LAYER_SETTINGS`` out of the native arguments and write it
        as the session's project configuration layer. The value is already
        a TOML assignment, placeholders filled. Returns the arguments that
        stay on the command line.

        Only an isolated worktree this transport made is written: a shared
        workspace never is, and a checkout that carries a configuration
        layer of its own is left as it is. Either stops the launch, since
        a session started without its route's instructions would be
        another session than the one configured."""
        if not self._is_codex(provider):
            return args
        kept, layered, index = [], [], 0
        while index < len(args):
            setting = args[index + 1] if index + 1 < len(args) else ""
            if args[index] in ("-c", "--config") and setting.partition(
                    "=")[0].strip() in self.PROJECT_LAYER_SETTINGS:
                layered.append(setting)
                index += 2
                continue
            kept.append(args[index])
            index += 1
        if not layered:
            return args
        names = ", ".join(s.partition("=")[0].strip() for s in layered)
        worktree = Path(workspace)
        if not self._is_own_worktree(worktree):
            raise RuntimeError(
                "the route's %s travel(s) as the session's project"
                " configuration layer, and this session has no isolated"
                " worktree to hold one (its workspace is %s)"
                % (names, workspace))
        target = worktree.joinpath(*self.PROJECT_LAYER)
        if target.is_file():
            try:
                first = target.read_text(encoding="utf-8",
                                         errors="replace").split("\n")[0]
            except OSError:
                first = ""
            if first.strip() != self.PROJECT_LAYER_MARK:
                raise RuntimeError(
                    "%s is the checkout's own configuration layer; the"
                    " route's %s cannot be written over it"
                    % (target, names))
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(str(target), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.PROJECT_LAYER_MARK + "\n"
                     + "".join(setting + "\n" for setting in layered))
        self._exclude(self.PROJECT_LAYER[0] + "/")
        return kept

    def _write_inputs(self, worktree, staged):
        target = worktree.joinpath(*self.INPUTS_DIR)
        target.mkdir(parents=True, exist_ok=True)
        for name, data in staged:
            safe = "".join(ch if ch.isalnum() or ch in "._-" else "_"
                           for ch in name)[:80] or "input"
            (target / (safe + ".md")).write_bytes(data)
        self._exclude_inputs()

    def stage_mail(self, call_id, files):
        """Accept a session's inbox, (name, bytes) pairs the caller has
        recorded, to be written into ``.autobot/inbox/`` of its isolated
        worktree when the session is launched. Held in memory until then;
        this adapter originates nothing."""
        self._mail_staged[call_id] = [(str(name), bytes(data))
                                      for name, data in files]

    @staticmethod
    def _mail_name(name):
        return "".join(ch if ch.isalnum() or ch in "._-" else "_"
                       for ch in str(name))[:120] or "message"

    def _write_mail(self, worktree, files):
        inbox = worktree.joinpath(*self.INBOX_DIR)
        inbox.mkdir(parents=True, exist_ok=True)
        for name, data in files:
            (inbox / self._mail_name(name)).write_bytes(data)
        worktree.joinpath(*self.OUTBOX_DIR).mkdir(parents=True,
                                                  exist_ok=True)
        self._exclude_inputs()

    def _call_worktree(self, call_id):
        """The isolated worktree this transport made for a call, or None."""
        task = _read_json(self._call_dir(call_id) / "task.json")
        if not isinstance(task, dict) or not task.get("workspace"):
            return None
        worktree = Path(task["workspace"])
        return worktree if self._is_own_worktree(worktree) else None

    def deliver_mail(self, call_id, files):
        """Write files into a running session's inbox. Only an isolated
        worktree this transport made is ever written; returns whether
        the files were written."""
        worktree = self._call_worktree(call_id)
        if worktree is None:
            return False
        self._write_mail(worktree, files)
        return True

    def read_outbox(self, call_id):
        """What a session has written in its outbox and was not collected
        yet: (name, bytes) for each file directly in it."""
        worktree = self._call_worktree(call_id)
        if worktree is None:
            return []
        outbox = worktree.joinpath(*self.OUTBOX_DIR)
        if not outbox.is_dir():
            return []
        out = []
        for path in sorted(outbox.iterdir(), key=lambda p: p.name):
            if path.is_file():
                try:
                    out.append((path.name, path.read_bytes()))
                except OSError:
                    continue
        return out

    def mark_sent(self, call_id, name, message_id=None):
        """Move one collected outbox file to the outbox's sent folder,
        named with the message id it became (or "unsent")."""
        worktree = self._call_worktree(call_id)
        if worktree is None:
            return False
        outbox = worktree.joinpath(*self.OUTBOX_DIR)
        source = outbox / Path(str(name)).name
        if not source.is_file():
            return False
        target = outbox / self.SENT_DIR / self._mail_name(
            "%s-%s" % (message_id or "unsent", source.name))
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(str(source), str(target))
        except OSError:
            return False
        return True

    def read_transcript(self, call_id):
        """A running session's provider-native record as it stands: the
        bytes obj-13 admits when the session ends, as far as the provider
        has written them, found as ``collect`` finds them (the session id
        from AutoSwarm's handle.json, or result.json once written). None
        when there is no session id or no record yet. Read only; this
        adapter originates nothing (D-TF-83)."""
        directory = self._call_dir(call_id)
        session_id = None
        for name in ("result.json", "handle.json"):
            try:
                record = _read_json(directory / name)
            except (ValueError, OSError):
                record = None
            if isinstance(record, dict) and record.get("native_session_id"):
                session_id = record["native_session_id"]
                break
        if not session_id:
            return None
        try:
            return self._collect_transcript(directory, session_id)
        except OSError:
            return None

    def _exclude_inputs(self):
        """Keep the inputs directory out of Git's view of every worktree
        (the repository's own info/exclude, which is local and never
        committed): a SOURCE_MODIFYING specialist's worktree must still
        read as clean, and the files can never be staged by accident."""
        self._exclude(self.INPUTS_DIR[0] + "/")

    def _exclude(self, line):
        """Add one line to the repository's own info/exclude, once."""
        git_dir = self._workspace / ".git"
        if not git_dir.is_dir():
            return
        exclude = git_dir / "info" / "exclude"
        try:
            text = exclude.read_text(encoding="utf-8") \
                if exclude.is_file() else ""
            if line in text.splitlines():
                return
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with open(str(exclude), "a", encoding="utf-8") as fh:
                fh.write(("" if not text or text.endswith("\n") else "\n")
                         + line + "\n")
        except OSError:
            pass

    def find_session(self, call_id):
        directory = self._call_dir(call_id)
        task = _read_json(directory / "task.json")
        if task is None:
            return None
        handle = _read_json(directory / "handle.json")
        result = _read_json(directory / "result.json")
        session_id = None
        if result is not None:
            session_id = result.get("native_session_id")
        elif handle is not None:
            session_id = handle.get("native_session_id")
        if session_id is None:
            return None
        # obj-11 evidence: the original task.json is the AutoSwarm
        # producer record that carries the received-prompt identity
        # (task["prompt"]), the Sequencer-minted call_id and the
        # provider selection. The native_session_id is obtained
        # independently from handle.json or result.json — the adapter
        # reads task.json's exact bytes without rewriting.
        evidence_bytes = (directory / "task.json").read_bytes()
        return {"native_session_id": session_id,
                "evidence": evidence_bytes}

    def positive_launch_failure(self, call_id):
        directory = self._call_dir(call_id)
        result = _read_json(directory / "result.json")
        if result is None:
            return None
        if result.get("outcome") != "failed":
            return None
        phase = (result.get("diagnostics") or {}).get("phase", "")
        if phase in ("startup", "handshake"):
            return result.get("error") or "launch failed at %s" % phase
        if not result.get("native_session_id"):
            return result.get("error") or "failed without establishing a session"
        return None

    def collect(self, call_id):
        directory = self._call_dir(call_id)
        result = _read_json(directory / "result.json")
        if result is None:
            return None
        session_id = result.get("native_session_id")
        witness_files = []
        result_path = directory / "result.json"
        if result_path.is_file():
            witness_files.append(
                ("obj-11", WITNESS_KINDS["obj-11"]["producer"],
                 result_path.read_bytes()))
        for entry_bytes in self._collect_governance(session_id):
            witness_files.append(
                ("obj-12", WITNESS_KINDS["obj-12"]["producer"],
                 entry_bytes))
        transcript_bytes = self._collect_transcript(
            directory, session_id)
        if transcript_bytes is not None:
            witness_files.append(
                ("obj-13", WITNESS_KINDS["obj-13"]["producer"],
                 transcript_bytes))
        collected = {
            "witness_files": witness_files,
            "outcome": normalize_outcome(
                result.get("outcome", "failed")),
        }
        content = result.get("content")
        if isinstance(content, str) and content:
            collected["artifact_bytes"] = content.encode("utf-8")
        return collected

    def release_workspace(self, call_id):
        """Remove the isolated worktree this transport created for one
        call, once the caller says the call's work has settled. Only a
        directory this transport made (its own prefix, directly under its
        workspace, recorded by AutoSwarm as the call's workspace) is ever
        removed; the shared workspace itself never is. Returns whether a
        worktree was removed."""
        task = _read_json(self._call_dir(call_id) / "task.json")
        if not isinstance(task, dict) or not task.get("workspace"):
            return False
        wt = Path(task["workspace"])
        if not wt.name.startswith(self.WORKTREE_PREFIX):
            return False
        if os.path.normcase(str(wt.parent)) != os.path.normcase(
                str(self._workspace)):
            return False
        if not wt.is_dir():
            return False
        proc = subprocess.run(
            ["git", "-C", str(self._workspace), "worktree", "remove",
             "--force", str(wt)], capture_output=True, text=True)
        return proc.returncode == 0

    def pending_requests(self, call_id):
        """The session's undecided native permission requests, read from
        AutoSwarm's own durable records
        (``calls/<call_id>/approvals/approval_*/request.json``): a
        request is pending while it has neither a decision nor a
        resolution and the call has neither ended nor been cancelled. A
        record still being written is simply not seen until the next
        look."""
        directory = self._call_dir(call_id)
        if (directory / "result.json").is_file() \
                or (directory / "cancel.json").is_file():
            return []
        approvals = directory / "approvals"
        if not approvals.is_dir():
            return []
        pending = []
        for path in sorted(approvals.glob("approval_*")):
            if (path / "decision.json").is_file() \
                    or (path / "resolution.json").is_file():
                continue
            try:
                request = _read_json(path / "request.json")
            except (ValueError, OSError):
                continue
            if isinstance(request, dict) and request.get("request_id"):
                pending.append(request)
        return pending

    def decide_request(self, call_id, request_id, decision, reason=""):
        """Relay the caller's decision on one request through the
        AutoSwarm CLI (``approve`` / ``deny``, scope ``once``). AutoSwarm
        owns the record of the decision; this adapter originates none."""
        if decision not in ("allow", "deny"):
            raise ValueError("decision must be 'allow' or 'deny'")
        args = ["approve" if decision == "allow" else "deny",
                call_id, request_id, "--scope", "once"]
        if reason:
            args += ["--message", reason]
        return self._cli(args)

    def _collect_governance(self, session_id):
        """obj-12: individual Helios command-governance decision files
        from the session's evidence tree at the configured gate root.

        Path: <gate_root>/evidence/integrity/sessions/<session_id>/commands/
        Each .decision.json is a Helios-owned record written by
        Write-IntegrityDecision during the specialist's execution.

        Returns a list of raw file bytes, one per decision file —
        never a combined array. Each entry is admitted as a separate
        witness so that extract_facts, identity_conflicts and
        authorization_direction_conflict (D-C4-14) operate on the
        original single-record shape they expect."""
        if self._gate_root is None or not session_id:
            return []
        evidence_dir = (self._gate_root / "evidence" / "integrity"
                        / "sessions" / session_id / "commands")
        if not evidence_dir.is_dir():
            return []
        entries = []
        for path in sorted(evidence_dir.glob("*.decision.json")):
            data = path.read_bytes()
            if data:
                entries.append(data)
        return entries

    def _collect_transcript(self, directory, session_id):
        """obj-13: the provider-native session record, exact original bytes.

        The registered producer is agent_clis (the CLI tool itself).
        AutoSwarm's stdout.log is a runner pipe capture, not a
        provider-native record, and is never used here.

        Collection searches for the native record in two ways:

        1. ``session_export_dir`` — a configured directory containing
           session records named ``<session_id>.session.json`` or as
           Codex native JSONL (``*<session_id>.jsonl[.zst]``).

        2. The Codex CLI's sessions directory at ``~/.codex/sessions/``
           (the provider's own storage), searched when no export
           directory is configured or when the export directory does
           not contain a matching file.

        The adapter reads the matching file's raw bytes without
        rewriting, preserving the producer-original content exactly.
        For compressed (.jsonl.zst) records the COMPRESSED bytes are
        admitted as the content-addressed evidence; the recognizer
        decompresses for fact extraction."""
        if not session_id:
            return None
        # Try configured export directory first
        if self._session_export_dir is not None:
            for suffix in (".session.json", ".jsonl", ".jsonl.zst"):
                candidate = (self._session_export_dir
                             / ("%s%s" % (session_id, suffix)))
                if candidate.is_file():
                    data = candidate.read_bytes()
                    if data:
                        return data
        # Try the configured Codex sessions directory
        codex_root = self._codex_sessions_root
        if codex_root is not None and codex_root.is_dir():
            match = self._find_codex_session(codex_root, session_id)
            if match is not None:
                data = match.read_bytes()
                if data:
                    return data
        # Try the Claude Code projects directory: the CLI stores session
        # transcripts at ~/.claude/projects/<slug>/<session_id>.jsonl
        # where the slug is the workspace path with separators replaced.
        claude_match = self._find_claude_code_transcript(
            directory, session_id)
        if claude_match is not None:
            data = claude_match.read_bytes()
            if data:
                return data
        return None

    @staticmethod
    def _find_codex_session(root, session_id):
        """Find a Codex native session JSONL by session UUID.
        The Codex CLI stores sessions as:
        <root>/YYYY/MM/DD/rollout-<date>-<session_id>.jsonl[.zst]"""
        for dirpath, _dirs, filenames in os.walk(str(root)):
            for name in filenames:
                if session_id in name and (name.endswith(".jsonl")
                                           or name.endswith(".jsonl.zst")):
                    return Path(dirpath) / name
        return None

    @staticmethod
    def _find_claude_code_transcript(call_directory, session_id):
        """Find a Claude Code session transcript by session UUID.

        Claude Code stores transcripts at:
        ~/.claude/projects/<slug>/<session_id>.jsonl
        where <slug> is ``claude_project_slug(workspace)``. The workspace
        is read from task.json in the call directory."""
        if not session_id:
            return None
        task = _read_json(call_directory / "task.json")
        if not isinstance(task, dict):
            return None
        workspace = task.get("workspace")
        if not isinstance(workspace, str) or not workspace:
            return None
        slug = claude_project_slug(workspace)
        claude_projects = Path.home() / ".claude" / "projects"
        candidate = claude_projects / slug / ("%s.jsonl" % session_id)
        if candidate.is_file():
            return candidate
        return None
