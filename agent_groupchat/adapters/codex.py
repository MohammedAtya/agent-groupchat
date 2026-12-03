"""OpenAI Codex CLI (`codex exec --json`)."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from ..skills import HOME, ancestors, scan_skill_dirs
from . import base
from .base import TALK_TEXT, Adapter, add_file, error_text, first_line, rel


def config(level):
    """Permission level -> Codex `-c` settings (sandbox + approvals)."""
    sandbox = "workspace-write" if level in ("work", "auto") else "read-only"
    conf = ["-c", f'sandbox_mode="{sandbox}"']
    if level == "auto":
        # Codex's "approve for me": when the sandbox blocks something (internet, a
        # folder outside the project...), Codex asks for escalation and its
        # automatic reviewer (guardian) approves or denies it, like Claude's auto mode.
        return conf + ["-c", 'approval_policy="on-request"', "-c", 'approvals_reviewer="auto_review"']
    return conf + ["-c", 'approval_policy="never"']


# WORK level: tests may open and connect to local ports (127.0.0.1), but still no internet.
# Codex's network proxy gives the sandbox a network of its own: only its own loopback, and
# outside traffic only through the proxy, which allows nothing (unless the user's own
# ~/.codex/config.toml allows some domains). Without the proxy feature, network_access would
# mean the whole internet, so it is only asked for when this Codex lists the feature. Checked
# on Linux only, so only there.
LOCAL_NETWORK = ["-c", "features.network_proxy=true",
                 "-c", "sandbox_workspace_write.network_access=true"]


class CodexAdapter(Adapter):
    id = "codex"
    name = "Codex"
    kind = "OpenAI's coding agent"
    color = "#10a37f"
    # No "edit": Codex has no "edit files but run no commands" setting.
    levels = ("talk", "read", "work", "auto")
    needs_sandbox = ("work", "auto")
    level_notes = {
        "talk": "Codex can't be stopped from reading files; it stays read-only and is told "
                "to only discuss.",
        "edit": "Codex has no \"edit files but run no commands\" setting.",
    }
    mode_texts = {
        "talk": TALK_TEXT,
        "read": "READ: you may read files and run read-only commands (your sandbox is "
                "read-only), but don't modify anything.",
        "work": "WORK: you may edit files and run commands inside the project folder "
                "(workspace-write sandbox; no internet).",
        "auto": "AUTO: you may run commands and edit files where the user asks. You start "
                "sandboxed to the project folder with no internet; if blocked, request escalated "
                "permissions and the automatic reviewer will approve or deny. Risky actions are "
                "blocked.",
    }
    intro_note = (" Note: in your workspace-write sandbox, empty read-only .git/.codex/.agents/.aws "
                  "folders can appear in the project; they are sandbox mount points, not real "
                  "files, so don't report them as project contents.")
    skill_syntax = "dollar"
    efforts = ("low", "medium", "high", "xhigh", "max")
    command = ["codex"]

    _features = {"at": 0.0, "proxy": False}  # `codex features list`, remembered for an hour

    def local_network(self):
        """Can this Codex give its sandbox local ports without internet (see LOCAL_NETWORK)?"""
        if not sys.platform.startswith("linux"):
            return False
        cache = self._features
        if time.time() - cache["at"] > 3600:
            from ..platform_support import resolve_command
            try:
                r = subprocess.run(resolve_command([*self.command, "features", "list"]),
                                   capture_output=True, text=True, timeout=20,
                                   stdin=subprocess.DEVNULL)
                cache["proxy"] = r.returncode == 0 and any(
                    line.split()[:1] == ["network_proxy"] and "removed" not in line
                    for line in r.stdout.splitlines())
            except (OSError, subprocess.SubprocessError):
                cache["proxy"] = False
            cache["at"] = time.time()
        return cache["proxy"]

    def run(self, ctx, prompt, level):
        sid = ctx.session
        conf = config(level)
        if level == "work" and self.local_network():
            conf += LOCAL_NETWORK
        if ctx.model:
            conf += ["-c", f'model="{ctx.model}"']
        if ctx.effort:
            conf += ["-c", f'model_reasoning_effort="{ctx.effort}"']
        out = {"files": [], "usage": None}

        def on_event(ev):
            t, it = ev.get("type"), ev.get("item") or {}
            kind = it.get("type")
            if t == "thread.started" and not sid:  # save right away so Stop keeps it resumable
                ctx.save_session(ev.get("thread_id"))
            elif t == "turn.completed":
                out["usage"] = ev.get("usage")
            elif t == "item.started" and kind == "command_execution":
                cmd = it.get("command") or ""
                m = re.fullmatch(r"/bin/(?:ba|z)?sh -lc (['\"])(.*)\1", cmd, re.S)
                ctx.step("$ " + (m.group(2) if m else cmd).split("\n")[0])
            elif t == "item.started" and kind == "reasoning":
                ctx.step("💭 thinking")
            elif t == "item.started" and kind == "web_search":
                ctx.step(f"🌐 searching the web: {it.get('query', '')}")
            elif t == "item.started" and kind == "mcp_tool_call":
                ctx.step(f"🔧 {it.get('server', '')}.{it.get('tool', '')}")
            elif t == "item.completed" and kind == "file_change":
                for c in it.get("changes") or []:
                    p = rel(c.get("path"), ctx.folder)
                    add_file(out, p)
                    ctx.step(f"✏️ editing {p}")
            elif t == "item.completed" and kind == "agent_message" and \
                    (it.get("text") or "").strip():
                ctx.step(first_line(it["text"]))
                ctx.preview(it["text"])

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf:
            outfile = tf.name
        try:
            start = [*self.command, "exec", "--skip-git-repo-check", "--json", *conf]
            text = prompt if sid else ctx.system_prompt + "\n\n" + prompt  # (intro: new sessions)
            stdin = text if len(text) > base.ARGV_LIMIT else None  # "-": read it from stdin
            arg = "-" if stdin else text
            if sid:
                cmd = [*start, "-o", outfile, "resume", sid, arg]
            else:
                cmd = [*start, "-C", ctx.folder, "-o", outfile, arg]
            code, err, why = ctx.stream(cmd, on_event, stdin=stdin)
            with open(outfile, encoding="utf-8", errors="replace") as f:
                text = f.read().strip()
        finally:
            os.unlink(outfile)
        u = out["usage"] or {}
        # (turn.completed's usage is the whole thread's so far: it adds up over `resume`)
        meta = {"files": out["files"], "cost": None,
                "session_tokens": [u.get("input_tokens", 0), u.get("output_tokens", 0)] if u else None}
        if why:
            return f"({why})", meta
        return (text or error_text(None, err, code)), meta

    def models(self, wait=False):
        """The models Codex itself lists (its own cache of them), e.g. gpt-6.2-sol."""
        home = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
        try:
            with open(os.path.join(home, "models_cache.json"), encoding="utf-8") as f:
                items = json.load(f).get("models") or []
        except (OSError, ValueError, AttributeError):
            return []
        return [{"id": m["slug"], "name": m.get("display_name") or m["slug"]} for m in items
                if isinstance(m, dict) and m.get("slug") and m.get("visibility", "list") == "list"]

    def resume_hint(self, session):
        return f"codex resume {session}"

    def skill_files(self, folder):
        roots = [os.path.join(HOME, ".codex", "skills"),
                 os.path.join(HOME, ".codex", "skills", ".system"),
                 os.path.join(HOME, ".agents", "skills")]
        roots += [os.path.join(d, ".agents", "skills") for d in ancestors(folder) if d != HOME]
        return scan_skill_dirs(roots), []
