# agent-groupchat: Spec

A local web app where **you and any number of AI agents** work together in one group chat, on one project folder.
Bring whatever AIs you have (Claude Code, Codex, Antigravity, Gemini CLI, Aider, or any OpenAI-compatible chat API), run
several copies of the same one, and give each a **role** (Planner, Lead, Tester, Reviewer…) with its own
**permissions**.

It grows out of the existing Claude + Codex group chat in `~/groupchat/`, which keeps working untouched while this is built.

Status: v1 (M0–M7) released as **0.1.0** on 2026-11-22 (GitHub + PyPI). **v2 (§14: ⚡ Race and 🧩 Split)** built and reviewed (Codex + an independent review, all findings fixed); released as **0.2.0**.

---

## 1. Goals and non-goals

**Goals**
- A tool strangers can install with one command and run on **Linux, macOS and Windows**.
- Works with **any mix of AIs** the user has, including several copies of the same one.
- Roles and permissions are **really enforced** through each AI's own permission system, not just requested in the prompt.
- Safe by default: an agent never gets more power than the user can see on its badge.

**Not in v1**
- Agents editing in parallel, each in **its own copy of the project**: that's **v2, see §14** (⚡ Race and 🧩 Split).
  In v1, editing agents take turns.
- A desktop app or `.exe`.

---

## 2. The repo

| Item | Decision |
|---|---|
| Name | `agent-groupchat` |
| Visibility | Public, on the user's GitHub account |
| License | MIT |
| Source folder | Clean copy in `~/groupchat_project/`; `~/groupchat/` is not turned into the repo |
| Never committed | `chats/`, `server.log`, `__pycache__/`, the vendored `.agents/skills/` (link to the original repo in the README instead) |
| Language | Python 3.10+, **standard library only**, no `pip install` step for dependencies |
| Install | `pipx install agent-groupchat` or `uvx agent-groupchat`; developers: `git clone` + `python -m agent_groupchat` |

**Package layout (proposed)**
```
agent_groupchat/
  __main__.py        # starts the server, opens the browser (Python's webbrowser module, all 3 OSes)
  server.py          # HTTP + security (Host/Origin/token checks, carried over as-is)
  chat.py            # chats, messages, routing, @mentions, storage
  workflow.py        # role order, plan pause, fix rounds, edit lock
  permissions.py     # levels, role defaults, overrides, Talk-only lock
  roles.py           # built-in + custom roles
  config.py          # ~/.agent-groupchat/ config: agents, roles, teams
  diffs.py           # snapshots + per-reply diffs (carried over)
  adapters/
    base.py          # the Adapter interface
    claude.py  codex.py  antigravity.py  gemini.py  aider.py  openai_api.py
  static/index.html
tests/
  fake_agent.py      # a pretend AI CLI used by all tests
```

---

## 3. Agents (the AIs)

### 3.1 Two kinds
- **Agent CLIs**: Claude Code, Codex, Antigravity (`agy`, Google's Gemini), Gemini CLI, Aider. They run in the chat's
  folder and can read, edit and (where the level allows) run commands. They keep every current feature: modes, diffs,
  live progress, resumable sessions.
  - **Naming:** the `agy` agent is called **Antigravity** and the `gemini` one **Gemini CLI**, never plain "Gemini":
    that name is left for a Gemini *chat API* added with an API key, and an agent named "Gemini" would get the id
    `gemini` and take `@gemini` away from the Gemini CLI agents. Google no longer serves the Gemini CLI to personal
    accounts; its error points them to Antigravity.
- **Chat APIs**: one adapter for any **OpenAI-compatible** endpoint (OpenAI, Ollama, OpenRouter, Groq, LM Studio…).
  Always **talk only**: no files, no tools.

### 3.2 Adapter interface
Every AI is an adapter with the same small interface:
- `detect()`: is it installed / reachable? (used for auto-detection and the **Test** button)
- `levels()`: which permission levels this agent can **enforce** (see §5.3)
- `run(session, prompt, level, folder, on_event)` → reply text, stats (time, cost, tokens, files changed), session id.
  Some CLIs report their whole session's totals: Claude Code's `total_cost_usd`, Codex's `turn.completed` usage and
  Antigravity's result usage add up over resumed turns. Their adapters return `session_cost` / `session_tokens`; the
  server keeps each agent's last totals per session (`chat.spent`) and shows each reply its own part (none for the
  first reply of a session started before totals were kept).
- `resume_hint(session)`: e.g. `claude -r <id>`, shown at the bottom of the chat

Claude and Codex become the first two adapters and must behave **exactly as they do today** before anything else changes.

### 3.3 Copies of the same AI
- Add as many copies of any AI as you like. Each copy is a **separate session** with its own memory of the chat.
- Auto-named "Claude 1", "Claude 2"…, and renamable ("Claude Tester"). `@claude2` / `@claude-tester` addresses one copy.
- Each copy can use **its own model** (e.g. Opus as Lead, a cheaper model as Tester). Default: the CLI's own default.
- And its own **reasoning effort**, where the CLI has one (Claude `--effort`, Codex `-c model_reasoning_effort=`,
  Antigravity `--effort`: low, medium, high, xhigh, max). Default: the CLI's own default. Model and effort can be
  changed in an open chat (**👥 Edit team**); the agent's next reply uses them, and it's told with a `[System]:` line.
- **Adding and removing agents in an open chat** (👥 Edit team, one Save with the other changes): a row with an
  `adapter` and no `id` is a new agent; `{"id", "remove": true}` takes one out. Not while agents work, a Debate runs,
  or (for removing) a Race/Split it's in isn't finished; at least 1 and at most MAX_AGENTS agents stay. A new agent
  gets the next free name (Codex 2, or Claude 3 after Claude 1 and 2) and an id no agent of the chat ever had;
  `joined` records the message index it joined at: it owes no reply to earlier messages, and earlier messages that
  addressed it don't hand off to it. It reads the chat from the start (or from the last Compact summary) on its first
  turn, in a fresh session. A removed agent goes to `chat.former` (id, name, AI) so its messages keep their name and
  color; what it still owed becomes *skipped*, and its failed replies can't be retried. Each change posts a system
  note ("➕ Codex 2 joined the chat as Reviewer", "➖ Codex left the chat") that the agents read as context; system
  notes never count as one agent addressing another.
- **Chat APIs from where agents are added:** **+ Add agent** (👥 Edit team) offers the saved chat APIs and
  "+ Chat API…"; the **API key…** tile in **+ New** opens the same form: presets (base URL + key variable name),
  **Test** (`POST /api/apis/check`: the API's `/models` with the key from the server's environment; no tokens; it
  lists the models for the Model box), **Save & add** (`POST /api/apis/add`: appended to config.json `apis` with an
  id made from the name, then added as a new row / card). The key itself is never sent or saved.
- A Participant chat API isn't shown as *limited*: talking is all it does. With a role that wants more (a Reviewer
  that should read files), it still is.
- Every agent's intro says what it runs on (or "your CLI's default model") and that only the user changes it, in
  **👥 Edit team**: not `/model` or the CLI's config, which don't apply to a CLI the group chat starts. The roster
  of the other agents names their model and effort when set.
- **Model names:** each adapter lists the models its CLI takes (Claude: its aliases and full names; Codex: the
  models in its own `models_cache.json` that it shows; Antigravity: `agy models`, fetched in the background and kept
  an hour). The page suggests them in the Model box. What the user types is matched to one: the exact id or display
  name, else every word in it plus the same numbers in order (`sol 6.2` → `gpt-6.2-sol`, `sol 6` → `gpt-6-sol`).
  Several matches: an error lists them. None: a name that looks like one passes as typed (a model newer than the
  list); otherwise an error names some of the listed models.

### 3.4 Where agents are configured
- `~/.agent-groupchat/config.json`, **plus** a settings page that edits that same file.
- **Presets**: installed CLIs (`claude`, `codex`, `agy`, `gemini`, `aider`) are found automatically on first launch; no setup needed.
- **API keys are never stored**: the config holds only the *name* of the environment variable that holds the key.

---

## 4. Roles

### 4.1 Built-in roles (can be copied, not edited)
| Role | Job | Default permission |
|---|---|---|
| **Planner** | Breaks the request into steps and asks questions before any work starts | read |
| **Lead** | Does the work | edit + commands |
| **Tester** | Writes and runs tests, reports what fails; must not change non-test code | edit + commands (non-test changes flagged ⚠) |
| **Reviewer** | Reads the Lead's changes, says what to fix or LGTM | read (+ read-only commands like tests, `git diff`) |
| **Critic** | Challenges the idea or approach, looks for what everyone missed | read |
| **Participant** | No special job (today's behavior) | edit + commands |

### 4.2 Custom roles
Name + job instructions + default permission. Made in the settings page (Roles tab) or the config file.

### 4.3 Assigning roles
- Roles are set **per chat**, per agent, when the chat is created, and can be changed during the chat.
- One agent can hold **several roles** (Claude 1 = Lead + Tester).
- Several agents can share **one role** (two Reviewers reply in parallel).
- **Only blocked combination:** the *same agent* as Lead and Reviewer of its own work.
  Two copies of the same AI (Claude 1 Lead, Claude 2 Reviewer) are fine, with no warning.
- No roles set = everyone is a Participant = today's behavior.

### 4.4 Several agents in one role: a focus each
Any role can be held by several agents (two Leads, three Testers…). To make them **split** the work instead of doing it
twice, each agent can get a **focus**: a short area like `login`, `database`, `backend API`.

- **Where:** a "Focus (optional)" box under the role checkboxes, in New chat, the Team dialog and saved teams.
  One focus per agent (it applies to all its roles). One line, up to 120 characters; empty = no focus.
- **What the agent is told** (in its intro, and in a `[System]` note when it changes):
  its own focus ("Your focus: login. Work on that area only…") and who else holds its role with which focus
  ("You share your role with Tester: Gemini (focus: database)"). Each workflow turn repeats it
  (Lead: "your part only: login"; Tester/Reviewer: "Your focus: login. Check that area only."; Planner/Critic:
  "Your focus: security risks. Look at it from that angle.", but not the final-plan turn, which merges it all).
  A focus is an area or angle, not a turn order: who plans first is the team order (↑ ↓).
  Agents in a role nobody else holds, without a focus, are told nothing new.
- **Leads take turns on one message:** with 2+ Leads, a plain message still goes to every Lead, one at a time
  (edit lock, §6.3). Each Lead reads the chat **when its turn starts**, so the second Lead sees the first Lead's
  reply and the files it changed, and is told to build on it instead of redoing it. A Lead keeps its turn until
  its reply is posted. The same holds for Testers. Participants still answer independently (they read the chat
  when the message arrives, as before).
- **Fix rounds:** with several focused Leads, Testers/Reviewers are asked to say whose area each problem is in,
  and each Lead fixes the problems in its own area.
- **Race / Split copies:** there the task you give wins. A racer is told "your usual focus is X, but here you do the
  task you're given". (Using the focuses as Split's parts is a later step.)

**Overlap warning (never a block).** The app checks every pair of agents that share a role (except Participant):

| Pair | Warning |
|---|---|
| neither has a focus | both do the whole task, one after the other; give each a focus, or use ⚡ Race |
| one has no focus | the one without a focus also covers the other's area |
| same focus | same words after ignoring case, plurals and filler words (`the`, `testing`, `check`…), or one focus's words are all in the other's (`login` / `login page`) |
| different focuses (`login` / `database`, `login api` / `login page`) | no warning |

- Roles that **edit** (Lead, Tester) get a **⚠** warning: the agents would do the same work twice and can undo each
  other's changes. On Create / Save the page asks "Keep this setup anyway?".
- Other roles (Planner, Critic, Reviewer, custom roles) get a soft **ℹ** note: two opinions on the same thing is
  often on purpose. No confirmation.
- The warning updates live while you edit the agents (`POST /api/overlaps` with the unsaved rows); it's the app
  that warns, before any tokens are spent, not an agent.
- It can only spot the same words: `login` vs `authentication` isn't caught (that would need an AI call).

---

## 5. Permissions

### 5.1 Levels
`talk` → `read` → `edit` → `edit + commands` → `auto`

- **auto**: the agent decides on its own and risky actions are blocked (Claude Code auto mode / Codex "approve for me").
  Only for agents that support it; you must confirm before turning it on.

### 5.2 How an agent's permission is decided
1. Each role gives a **default** level.
2. If the agent holds several roles, it gets the **highest** of their defaults.
3. You can **raise or lower** it per agent. Raised above the role default → the agent's badge shows **⚠ raised**.
4. **🔒 Talk-only lock** (one button per chat): everyone drops to `talk` at once; unlocking restores each agent's own level.
5. The old chat-wide modes (Talk only / Can work / …) are **removed**; points 1–4 replace them.

### 5.3 Enforcement per agent: never quietly loosened
Every level maps to the agent's **real** permission flags. If an agent can't enforce a level, the settings page and
New chat screen **grey that combination out and give the reason**. The app never silently gives an agent more power.

| Level | Claude Code | Codex | Antigravity | Gemini CLI | Aider | Chat API |
|---|---|---|---|---|---|---|
| talk | ✅ `--tools ""` (no tools) | ⚠ read-only sandbox, told to only discuss¹ | ✅ Default mode + deny rules for read, write, command, MCP and URL tools | ✅ policy denying every tool | ⚠ ask mode, told to only discuss¹ | ✅ (has no tools) |
| read | ✅ read tools + `git diff/log/status`, tests in the sandbox | ✅ `read-only` sandbox | ✅ deny write and MCP tools; commands only in agy's terminal sandbox (`--sandbox`, `proceed-in-sandbox`), so a Reviewer can run the tests; where that sandbox can't start, commands denied too | ✅ `--approval-mode default` | ✅ ask mode | ❌ |
| edit | ✅ edit tools, no Bash | ❌ no "edit but no commands" setting | ✅ deny command and MCP tools | ✅ `--approval-mode auto_edit` | ✅ code mode, shell commands off, no auto-commits | ❌ |
| edit + commands | ✅ sandboxed Bash (bubblewrap / macOS) | ✅ `workspace-write` (bubblewrap / macOS)³ | ✅ `--sandbox --mode accept-edits`, tool policy `proceed-in-sandbox`, MCP denied (needs agy's sandbox)² | ✅ `yolo` inside `--sandbox` (needs Docker/Podman, or Seatbelt on macOS) | ❌ no sandbox | ❌ |
| auto | ✅ auto mode | ✅ approve-for-me (needs the sandbox) | ❌² | ❌ | ❌ | ❌ |

¹ The AI can still read files; it's told to only discuss, and the after-reply check (§5.4) flags any change.
³ No internet. On Linux, when `codex features list` lists `network_proxy` (checked once an hour), *edit + commands*
adds `-c features.network_proxy=true -c sandbox_workspace_write.network_access=true`: the sandbox gets a network of its
own with only its loopback (tests can listen on and connect to 127.0.0.1; the user's real local services are not
reachable), and outside traffic only through Codex's proxy, which allows nothing unless the user's own Codex config
allows domains (verified on codex-cli 0.172.0). Without the proxy feature, `network_access` alone would open the
internet, so it's never sent then. Other systems: not checked, so not sent.
² Antigravity's rules come per run in `--settings` (never saved). A denied tool just fails and the agent carries on; a
tool that would need approval is auto-denied in a headless `agy` turn (often ending it), so the app explains that error
instead. *edit + commands*: commands run without asking but only inside agy's terminal sandbox, where the project
folder is the only writable place (verified on agy 1.5.18: writes to the home folder fail, the file tools' writes
outside the project are auto-denied; Google's docs also list temporary and build-cache folders as writable); there is
deliberately no `command(*)` allow rule, which would let commands run outside the sandbox. The level is only offered when
agy's sandbox can start: macOS, or Linux with user namespaces allowed (`unprivileged_userns_clone` / `max_user_namespaces`
not 0) and either no Ubuntu AppArmor user-namespace restriction or a profile that attaches to agy's path and allows
`userns` (comments, `deny userns` and other paths don't count; README); otherwise it's *(limited)* with the fix as the
reason. Native Windows: not offered. If the check is ever wrong, agy falls back to asking before each command, which a
headless turn auto-denies (verified on 1.5.18 with these settings): commands are refused, never run unsandboxed.
Every level sends **empty** `allow` and `ask` lists: `--settings` keeps lists it isn't given from the user's saved agy settings,
and a saved allow rule would let matching commands run unsandboxed when the sandbox can't start (verified; empty lists stop it).
The Talk-only lock also applies to an agent that was waiting for its turn when you switched it on.
A level an AI can't enforce is greyed out; a level that needs a missing sandbox drops to the next
level down, and the agent's chip says *(limited)* with the reason. Verified against Claude Code 2.1,
Codex CLI 0.171, Antigravity CLI 1.5.18, Gemini CLI 0.70 (installed source) and Aider 0.86 (docs + source).

### 5.4 After-reply check
After every reply, the app compares the folder before and after. If an agent changed files its level didn't allow
(or a Tester changed non-test files), the reply is flagged **⚠**. This already exists for the Reviewer and is generalized.

### 5.5 Native Windows
Neither Claude Code's nor Codex's command sandbox works properly on native Windows (they do in WSL). There,
`edit + commands` and `auto` are unavailable and a banner suggests WSL for full features.

---

## 6. Workflow: who answers when

### 6.1 Order of turns
For each user message in a chat with roles:

**Planner + Critic → ⏸ wait for your OK on the plan → Lead → Tester → Reviewer → back to you**

- Roles nobody holds are skipped. Without a Planner, it starts at the Lead.
- The plan stage takes turns in **team order** (Planners and Critics alike: a Critic placed first goes first). The user
  sets the order when creating the chat and changes it any time with **↑ ↓** in **👥 Edit team** (saving every row
  reorders `chat.agents`; a partial update keeps the order). The first agent with nothing above it is told so. Each one reads the plan so far
  (a later Planner builds on the first one's plan instead of writing its own) and is asked to answer what the
  ones before it asked it. Team members outside the plan that a plan reply asks a question (a line that names
  them and has a `?`; just naming them doesn't count) then answer once, read-only and told not to start the work;
  they keep their place in the workflow (your message still shows them waiting for their own step). With more than
  one turn, the first Planner then writes **one final plan**: what they
  agreed on, the steps and who does what, any disagreement left, and the questions only the user can answer.
  No final plan when nobody else answered, or when Retry re-asks one reply. Stop, or a new message, ends the turns.
- **A question, not a task:** on a new message (not your reply on a waiting plan), the first Planner is told it may
  answer a plain question or small talk and end with the line `NO PLAN`. Then the line is taken off (`meta.no_plan`),
  the flow ends there (no Critic, no final plan, no ⏸ wait), and every other agent in the flow answers your message
  for itself, one at a time in team order: read-only, with no stage, so no `VERDICT` line. Each is asked to answer
  from its role's angle where it helps (Lead: how much work each option is; Tester: how to test it and what's risky;
  Critic: weak spots; Reviewer: what could be missed; Planner: the steps; plus its focus), and its role is shown under
  the reply (`meta.role`). This offer goes to whoever
  takes the first turn, Planner or Critic.
- The pause after the plan exists so a plan you don't like doesn't waste tokens on work. Typing the OK instead of
  pressing **▶ Go ahead** works too: a reply (or a decision button) that starts with an OK ("go ahead", "ok, start
  building", "@claude-1 Go ahead with this plan", "lgtm") is saved with `mode: "go"`, asks nobody, and goes ahead.
  A note after the OK, set off by a mark or but/and/with… ("go. but keep it private", "Go (local commit only)", "go
  ahead but use sqlite"), stays in the message, so the Leads read it with the plan. Anything else ("go back to step
  2", "start over", "ok but change step 2") is feedback on the plan. While you type, the hint under the box says
  which one it is.
- Agents with **no role** (Participants) answer as today: together, then N discussion rounds.
- `@name` still asks one agent directly, outside the order.

### 6.2 Automatic fixes
If the Tester or Reviewer finds problems, the Lead automatically does **1** round of fixes, then it comes back to you.
Per-chat setting: 0–3 rounds. If a Tester or Reviewer still says `VERDICT: FIX` after the last round, a system note
(⏹) names them, instead of stopping silently, and the chat keeps `fixable`. **🔧 Fix it** in the flow bar
(`POST …/fix`), or a message that asks for it ("fix it", "ok do a fix round", "@claude fix what they found", also with
a note after it), runs one more round without a new plan: a user message (`mode: "fix"`), then work → test → review,
the Lead told the user asked it to fix what they found. Its automatic fix rounds follow as usual. Any other message
drops the offer ("fix the login page too" is a new task).

### 6.2a Commit after the checks
With a Tester or Reviewer, the Lead's work (and fix) note says not to commit or push in that step. When every verdict
of the last check is `VERDICT: LGTM` and files changed in the flow, a **commit** step follows: the first Lead is
asked to commit only this work's files on the current branch, never to push unless asked, and not to create a
repository unless asked. With **📦 Commit when it passes** (per chat, `auto_commit`, off by default) it commits;
otherwise only if the user asked for a commit (request, approved plan or a note), else it replies `PASS` (not
posted). No commit step after FIX, a missing verdict, or no changed files.

### 6.2b Loose ends
Leads (also in fix rounds) and Race/Split agents are asked to end with a `LOOSE ENDS:` line and one `- item` per line
for anything unfinished or temporary (TODOs, shortcuts, skipped cases), or to leave it out. The server moves that list
into `meta.loose_ends` (up to 15 items, 300 characters each; inline `code` kept; "none" means none); the page shows it as
a ⚠ checklist under the reply and on the copy's card in a Race/Split, so it's seen before **Use this one**. Testers and
Reviewers in the workflow are told the Leads' loose ends and asked whether they matter. A reply that is only the list
stays as it is. A `CHOICES:` line may follow the list (it's always the last line).

### 6.2d Stop
**■ Stop** stops what runs: the agents' replies, a running workflow stage, Race/Split stage or Debate. What only waits
for you stays: a plan waiting for **Go ahead** (its later-stage agents go back to the request, so they still get it
and the plan) and Split parts waiting for the OK. **Go ahead** clears the stop. A reply you stopped is never asked
again by itself and keeps its *stopped* label (later turns may still read the message as context, but its `/skill`
doesn't run); **↻ Retry** re-asks it.

### 6.2c Hand-off pause
Hand-offs (an agent addressing another) stop after 3 (`MAX_HANDOFFS`, counting each agent asked, so a reply that
addresses two agents uses two). If someone is still addressed then, the
chat says so ("⏸️ Paused after 3 hand-offs… reply to let them go on") instead of stopping silently.

### 6.3 Editing agents take turns
Agents that can edit run **one at a time** (edit lock). talk/read agents run in parallel.
Leads and Testers that wait for their turn read the chat when the turn starts (§4.4).
(v2: ⚡ Race and 🧩 Split let editing agents work at the same time, each in its own copy; see §14.)

### 6.4 Carried over unchanged
Hand-offs (`@codex …` in a reply), PASS for "nothing to add", Stop, Retry / Reply, live progress, live preview,
reply stats, ▸ Diff, Compact, Markdown rendering, Export, skills (`/skill-name`), real resumable sessions.

---

## 7. Screens

### 7.0 Layout (v0.6)
Three columns: **chats** (with search) · **the chat** · a **panel** on the right with the Team (one card per agent:
role, permission, live status ● working / … waiting / ✓ done and its current step; click = edit roles), the chat's
settings (🔔 notifications, 🔒 Talk-only lock, discussion rounds, fix rounds), actions (edit roles & permissions,
rename, compact, export, delete) and "Continue in a terminal" (one line per agent with a copy button).
**⟩ Hide panel** folds it (remembered per browser); the header then shows the agents' faces with status dots and
what they're doing; **⟨ Show panel** or a click on the faces brings it back. Windows under 900 px start folded and
the panel opens over the chat; under 700 px the chat list is behind **☰**. A tap outside closes either; Esc too.
The composer has **tabs** that set what Send does: 💬 Message · ⚡ Race · 🧩 Split (opens the Split dialog) ·
⚖ Debate; a tab that can't run is greyed out with the reason, and after sending it goes back to Message.
Agent replies show the name, role and mode as tags and the verdict as a badge (the `VERDICT:` line itself is hidden).

### 7.1 New chat
One dialog with three numbered sections and **Create chat** always visible with a summary:
1. **Project folder**, with the recent folders as one-click chips.
2. **Who's in this chat?** One tile per AI (installed CLIs, configured chat APIs, and "API key…" which opens
   Settings): a tap adds that AI, another tap adds a copy (×2), **−** removes one. Presets: Just chat, Build +
   review, Full team, Debate club, and every saved team. A line shows the resulting flow ("Claude 1 plans → ⏸ your
   OK → Claude 2 works → Codex reviews"). One card per agent: name (optional; the placeholder is the name it will
   get), role pills, and **More ▾** with model, effort, permission (default follows the roles) and focus. Overlapping
   roles are warned about under the cards (§4.4).
3. **Options**: chat name, discussion rounds, fix rounds, Talk-only lock, and **Save as team** (stores this setup,
   e.g. "Claude builds, Codex reviews", so it's a preset next time).

### 7.2 Settings: 3 tabs
- **Agents**: auto-detected CLIs (✅ found / ❌ not installed); add chat APIs (address, model, *name of the env variable*
  that holds the key); **Test** button sends a tiny "hello" and shows ✅/❌.
- **Roles**: built-ins (copy to adjust) and your own roles (name, job, default permission).
- **Teams**: rename, edit, delete saved teams.

### 7.3 In the chat
Each agent has a card in the panel with its name, role(s), permission level, ⚠ if raised, and its live status (§7.0).

### 7.4 Notifications and decision buttons
- **🔔 Notifications** in the panel (off by default, remembered in the browser): while the tab is in the background, a short
  sound plus a desktop notification when the open chat's turn ends (also when it ends between two of the page's
  checks) ("Claude and Codex replied", "…asked you to
  choose", "Failed: …"), a plan waits for **Go ahead**, Split parts wait for an OK, or a Race / Split is done. Turning it on
  asks the browser's permission; if notifications are blocked, the sound and tab title still work.
- **Tab title** counts replies that arrived while the tab was in the background: `(2) Group Chat` (always on).
- **Sidebar:** other chats with new messages since you last opened them get a ● and bold title (counted by
  messages, so renaming a chat doesn't mark it).
- **Decision buttons:** agents are told they may end a reply with one line `CHOICES: a | b | c` (2–5 options, each
  up to 80 characters; Testers and Reviewers put it just before their closing `VERDICT:` line). The server removes that line from the reply and keeps the options (`meta.choices`); the page
  shows them as buttons under that reply until you send your next message. A click sends `@agent option` with
  `reply_to`, so it answers that agent only, like **↩ Reply**, even if the option names another agent. An invalid line (1 or 6+ options, too long) stays as plain text; Export
  lists the options. Race/Split copy replies don't get buttons.

---

### 7.5 ⚖ Debate
A button next to 🧩 Split (2+ agents): the message box text is debated instead of answered. Agents get stances in
chat order: For, Against, Neutral, For… Round 1: each makes its case; round 2: each answers the others' strongest
points (both rounds in parallel, each sees everything posted before); then a judge gives an impartial verdict (the
first Critic, else the first Planner, else the Neutral agent, else the first agent), ending with `CHOICES:` when the
user has to pick. Everyone is capped at **Read** (nobody changes files) and the workflow, Race and Split aren't used.
About 2 × agents + 1 turns. Stop ends it; debate replies can't be retried (start a new one); a restart drops a
Debate that was running. It can't start while a Split's parts wait for your OK. What you write while it runs isn't
taken into the debate: debaters read the chat only up to your next message, which is answered on its own afterwards.

### 7.6 💬 Comments on diff lines
In a reply's **▸ Diff**, every added, removed and context line is clickable (file and line number come from the
diff's hunk headers; removed lines use the old line number). A comment goes into a tray above the message box (it
survives the chat redrawing); several can be collected, for several agents. **Send N comments to X** posts one message
to that agent only (`reply_to`), e.g. ``@claude Review comments on your changes: - `app.py` line 42 (`return x`):
handle None``. Commented lines are marked. Diffs of Race/Split copies aren't commentable (their changes live in the
copy). Switching chats throws unsent comments away.

## 8. Storage
Everything lives in **`~/.agent-groupchat/`** on all 3 OSes: `config.json` (agents, roles, teams), `chats/`, `logs/`.
The app folder holds only code, so updating or reinstalling never touches your data, and your data can't end up in git.

---

## 9. Platforms
| OS | Status |
|---|---|
| Linux | Full. Sandbox via `bubblewrap`; README keeps the Ubuntu 23.10+ AppArmor fix |
| macOS | Full. Both CLIs sandbox natively |
| Windows (WSL) | Full |
| Windows (native) | Works; command-running levels unavailable (§5.5) |

The bash launcher is replaced by the Python entry point (`agent-groupchat`), which works the same everywhere.

---

## 10. Tests
- **Fake AIs**: `tests/fake_agent.py` acts like an agent CLI and gives fixed answers, instantly and for free.
- What's covered: `@name` routing (incl. copies), role order + plan pause, fix rounds, permission mapping per adapter
  (the right flags are passed), ⚠ raised badge, Talk-only lock, edit lock (editors take turns), Reviewer/Tester ⚠ checks,
  config/teams load and save, Host/Origin/token security checks.
- **GitHub Actions** runs all tests on Linux, macOS and Windows on every push.

---

## 11. README
What it is + a GIF of a chat in action · one-command install · quick start · supported AIs and which permission
levels each can enforce (the §5.3 table) · **Safety** (raised permissions, Auto, no sandbox on native Windows,
"more agents = more cost") · link to Matt Pocock's skills · MIT license.

---

## 12. Milestones
Built in this group chat with **Lead + Review**: Claude leads, Codex reviews each milestone, the user approves between milestones.

| # | Milestone | Done when |
|---|---|---|
| M0 | Repo setup: copy `server.py`, `index.html`, README into `groupchat_project`; `.gitignore`, `LICENSE`, `git init`; storage moves to `~/.agent-groupchat/` | Runs from the new folder; no private files tracked |
| M1 | Adapter refactor: `Adapter` interface; Claude + Codex as adapters; fake-agent test harness | Behaves exactly like today; tests green |
| M2 | Any number of agents + copies, names, `@name`, per-copy model | A chat with Claude 1 + Claude 2 + Codex works |
| M3 | Roles, permissions (§5), workflow order, plan pause, fix rounds, edit lock | All §10 role/permission tests green |
| M4 | New adapters: Gemini CLI, Aider, OpenAI-compatible API; finalize §5.3 table | Each passes the Test button and its adapter tests |
| M5 | New chat screen, Teams, Settings page (Agents / Roles / Teams) | Everything in §7 is usable from the browser |
| M6 | Cross-platform: Python launcher, per-OS sandbox checks, Windows fallback + banner | CI green on all 3 OSes |
| M7 | Packaging (`pyproject.toml`, entry point), README + GIF, first public release on GitHub + PyPI | `pipx install agent-groupchat` works on a clean machine |

Pushing to GitHub and publishing to PyPI happen **only when the user says so**.

---

## 13. Small defaults I chose without asking (say if you want any changed)
- On first launch, existing chats in `~/groupchat/chats/` are **offered** for one-time import (copied, never moved).
- Max agents per chat: no hard limit, but a warning above 5 ("more agents = more cost and slower turns").
- The Talk-only lock is off by default for new chats.
- Custom role names must be unique; built-in role names are reserved.
- A Tester's "test files" = paths matching `test*`, `*_test.*`, `*.test.*`, `*.spec.*`, or anything under `tests/`, `test/`, `__tests__/` (configurable per role).

---

## 14. v2: ⚡ Race and 🧩 Split (agents working at the same time)

Two ways for agents that can edit to work **at the same time**, each in **its own copy of the project**:

| | ⚡ **Race** (quality) | 🧩 **Split** (speed) |
|---|---|---|
| What | every editing agent does **the same task** its own way | the task is divided; each agent does **a different part** |
| Tokens / time | ~N× tokens, time of one | ~1× tokens, up to N× faster |
| At the end | Tester + Reviewer compare the copies; **you pick one** (or Combine) | the parts are **merged automatically**, then tested and reviewed |

### 14.1 Triggers
- Two tabs above the message box: **⚡ Race** and **🧩 Split**. They send *this one message* that way; every other
  message works as in v1. Each tab is greyed out with the reason when it can't run ("needs 2+ agents that can edit",
  "the folder isn't a git repo").
- **Who takes part:** every agent whose permission is **Edit** or higher (Leads and Participants that can edit).
  Read-only agents (Planner, Critic, Reviewer) don't get a copy.

### 14.2 Git and the copies
- The copies are **git worktrees**, so the project folder must be a git repo. If it isn't, the buttons are greyed
  out next to an **"Initialize git here"** button (`git init` + a first commit of the current files; the files
  themselves don't change).
- Copies live in `~/.agent-groupchat/worktrees/<chat>/<agent>/`, each on its own branch `agent/<chat>/<agent>`.
  **Your project folder isn't touched** until you choose.
- Each copy starts from **exactly what's in your folder right now**, uncommitted and new (not ignored) files
  included: the app makes a snapshot commit with a temporary git index, so your own staging area and files stay
  untouched.

### 14.3 ⚡ Race
1. All editing agents get the same message and work **in parallel**, each in its copy. The edit lock doesn't apply
   between copies (different folders).
2. **Tester** (if any) **runs the tests in every copy** (it doesn't write tests here) and reports per copy, e.g.
   "Claude 2: 12/12 pass · Codex: 11/12". A Tester that changes files in a copy gets the usual ⚠.
3. **Reviewer** (if any) gets **every copy's diff and test results side by side**, says which is best and why.
4. **Compare view:** one card per copy (agent, diff, test results, stats, the Reviewer's pick marked) with
   **"Use this one"**, plus **"Combine"**: pick two copies, and an agent (the first Lead, else the first editing agent)
   merges them in a new copy, fixes the clashes and runs the tests; the result appears as a new card.
5. **No automatic fix rounds** in a Race (fixing every copy multiplies the cost): pick one, then ask as usual.

### 14.4 🧩 Split
- Pressing 🧩 Split opens a small panel:
  - **"Let the Planner split it"** (needs a Planner): the Planner's plan assigns parts to agents
    ("Part 1: API → Claude 2; Part 2: page → Codex"); you OK it with the ⏸️ pause, or reply to change it.
  - **"I'll split it myself"**: one text box per editing agent with its part; empty = no part. No Planner and no
    pause needed: the agents start at once.
- Parts must be **independent** (buildable at the same time). If the Planner finds the task can't be split that
  way, it says so and the message runs normally with one Lead. (Ordered parts come later.)
- When all parts are done, the app **merges them into one combined copy** (git merge). If parts changed the same
  lines, the Lead fixes the clash in that copy. Then the **Tester and Reviewer check the combined result**, with the
  chat's normal **fix rounds** (§6.2). Finally you press **"Use this"**.

### 14.5 "Use this one", Combine, cleanup
- **"Use this one" / "Use this"** copies that copy's changes (relative to its snapshot) into **your folder,
  uncommitted**: you review and commit them yourself. If your folder changed in the same places meanwhile, the app
  stops, says which files clash, and offers Combine instead. Nothing is ever overwritten silently.
- Copies you didn't pick stay until your **next Race/Split** in that chat or **🗑 Discard copies**; then the
  worktrees and their branches are deleted. Deleting the chat deletes its copies.

### 14.5b Known limits of the copies
- Copies are git worktrees, so they **share the user's stash and branches**. Agents in a copy are told
  not to use `git stash` or touch branches. After each of their turns the app removes stash entries
  made inside a copy (so the user's `git stash pop` never brings in unapproved work), and if a stash
  entry or branch disappeared it doesn't undo that (it may have been the user) but posts the command
  that restores it.
- **Submodules aren't copied** (they're empty in the copies); the chat says so when a Race/Split starts.
- Projects with **symlinks that lead outside them** can't use Race/Split.
- **Git-ignored files** (`.env`, `node_modules`, `.venv`, local configs) aren't in the snapshot, so each new copy
  (racers, parts, and the merged/combined result) gets them copied in: real copies, never links, so an agent can't
  change the user's files through them. Symlinks among them are copied as links, never followed: an absolute
  link into the user's project is re-pointed to the same place in the copy (if that exists there), and any link that
  would still lead out of the copy (to the user's files, elsewhere on disk, or another agent's copy) is removed and
  named in the chat's note. Links are judged by where their whole chain ends, so the order they're checked in
  doesn't matter; read-only folders are opened for a moment to remove one. Named pipes, sockets and device files
  are skipped, and an entry that can't be copied completely is removed again (never half a copy, with unchecked
  links) and listed as "couldn't be copied". **If a copy can't be made safe** (a link or half copy that can't be deleted), that
  copy is an error and no agent works in it. Skipped: caches and
  build output (`__pycache__`, `.pytest_cache`, `dist`, `build`, `target`, `.next`…) and empty folders. Limit per
  copy: 500 MB / 60,000 files; an entry that would go past it is left out. The first copy posts one note listing
  what was copied and what was left out (with sizes, or "over 500 MB"), and the agents and Testers in copies are
  told what's missing so they can install it or say so. The files stay ignored in the copy, so they're never part
  of what **Use this one** applies.

### 14.6 Sessions inside copies
Claude Code and Gemini CLI keep sessions **per folder**, so an agent's chat session can't simply continue inside a
copy. A Race/Split turn therefore runs each agent in a **fresh session in its copy** (decided 2026-11-22; works
the same for every AI):
- If the chat so far is **short** (under ~30,000 characters), the agents get **the chat itself**.
- If it's **longer**, the chat's first agent writes **one summary** (read-only, like Compact) and **all agents share
  it**: one extra turn per Race/Split, not one per agent.
- Each agent's **normal session continues afterwards** and sees everything that happened in the chat (the parts,
  the reviews, which copy you picked).
- (Considered and dropped: forking each CLI's real session into the copy. Better memory, but it depends on where
  each CLI stores its session files, which can change with any update, and it doesn't work for Gemini, Aider or
  APIs.)

### 14.7 Milestones
| # | Milestone | Done when |
|---|---|---|
| V1 | Copies: git check + "Initialize git here", snapshot (incl. uncommitted), worktrees, diffs, "Use this one", cleanup | tests on throwaway git repos: copies, apply, clash detection, cleanup |
| V2 | ⚡ Race: button, parallel runs in copies, Tester per copy, Reviewer comparison, compare view, Combine | a Race with fake agents works end to end in the browser |
| V3 | 🧩 Split: panel (Planner split / own split), parallel parts, auto-merge + conflict fix, checks + fix rounds | a Split with fake agents works end to end, incl. a clash |
| V4 | README + demo, CI green on 3 OSes, release **0.2.0** | `pipx install agent-groupchat` gets 0.2.0 |

