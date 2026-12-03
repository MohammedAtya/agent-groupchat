"""Roles, permission levels and the workflow: Planner -> your OK -> Lead -> Tester -> Reviewer."""
import json
import os
import shutil
import unittest

from tests.helpers import ChatTest, srv
from tests.test_multi_agent import caller

LGTM = "Looks good.\nVERDICT: LGTM"
FIX = "The empty-input case crashes.\nVERDICT: FIX"


def a(adapter, *roles, **kw):
    return {"adapter": adapter, "roles": list(roles), **kw}


class Levels(ChatTest):
    def test_role_defaults(self):
        c = self.chat(agents=[a("claude", "planner"), a("claude", "lead"), a("claude", "tester"),
                              a("claude", "reviewer"), a("claude", "critic"), a("claude")])
        self.assertEqual([srv.level_of(c, b) for b in srv.agent_ids(c)],
                         ["read", "work", "work", "read", "read", "work"])

    def test_two_roles_get_the_higher_default(self):
        c = self.chat(agents=[a("claude", "planner", "lead"), "codex"])
        self.assertEqual(srv.level_of(c, "claude"), "work")

    def test_override_up_is_flagged_raised(self):
        c = self.chat(agents=[a("claude", "planner", level="work"), a("codex", "lead", level="read")])
        up, down = srv.level_info(c, "claude"), srv.level_info(c, "codex")
        self.assertEqual((up["level"], up["raised"]), ("work", True))
        self.assertEqual((down["level"], down["raised"]), ("read", False))

    def test_lock_drops_everyone_to_talk(self):
        c = self.chat(agents=[a("claude", "lead", level="auto"), "codex"], lock=True)
        self.assertEqual({b: srv.level_of(c, b) for b in srv.agent_ids(c)},
                         {"claude": "talk", "codex": "talk"})

    def test_without_sandbox_levels_drop_and_say_why(self):
        self.sandbox = False
        c = self.chat(agents=[a("claude", "lead"), a("codex", "lead")])
        cl, cx = srv.level_info(c, "claude"), srv.level_info(c, "codex")
        self.assertEqual((cl["level"], cx["level"]), ("edit", "read"))
        self.assertIn("sandbox", cl["limited"])
        self.assertIn("sandbox", cx["limited"])

    def test_unenforceable_choice_is_greyed_with_reason(self):
        c = self.chat()
        self.assertEqual(srv.level_info(c, "claude")["choices"]["edit"], "")
        self.assertIn("edit files but run no commands", srv.level_info(c, "codex")["choices"]["edit"])

    def test_same_agent_cant_review_its_own_work(self):
        with self.assertRaises(ValueError) as e:
            srv.parse_agents([a("claude", "lead", "reviewer")])
        self.assertIn("review its own work", str(e.exception))

    def test_unknown_role(self):
        with self.assertRaises(ValueError):
            srv.parse_agents([a("claude", "boss")])

    def test_custom_role_from_config(self):
        with open(srv.CONFIG_FILE, "w") as f:
            json.dump({"roles": [{"name": "Translator", "job": "Translate UI text to Turkish.",
                                  "level": "edit"}, {"name": "Lead"}, "junk"]}, f)
        try:
            c = self.chat(agents=[a("claude", "translator"), "codex"])
            self.assertEqual(srv.level_of(c, "claude"), "edit")
            self.assertIn("Translate UI text to Turkish.", srv.intro("claude", c))
            self.assertNotIn("lead-2", srv.roles_now())
        finally:
            os.remove(srv.CONFIG_FILE)


class Flow(ChatTest):
    def order(self):
        return [caller(r) or r["style"] for r in self.calls()]

    def test_lead_then_reviewer(self):
        self.rules({"style": "codex", "reply": LGTM})
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")])
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude", "codex"])
        self.assertIn("(Workflow · Lead: do the work", self.calls("claude")[0]["argv"][-1])
        review = self.calls("codex")[0]["argv"][-1]
        self.assertIn("(Workflow · Reviewer: Claude just did the work above.", review)
        self.assertIn("VERDICT: LGTM", review)
        r = self.replies(c, "codex")[0]["meta"]
        self.assertEqual((r["role"], r["stage"], r["verdict"]), ("Reviewer", "review", "LGTM"))
        self.assertEqual(c["messages"][0]["to"], ["claude", "codex"])
        self.assertIsNone(c["flow"])

    def test_reviewer_runs_read_only(self):
        c = self.chat(agents=[a("codex", "lead"), a("claude", "reviewer")])
        self.send(c, "build it")
        argv = self.calls("claude")[0]["argv"]
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertIn("Bash(git diff:*)", argv)
        self.assertNotIn("Write", argv[argv.index("--allowedTools"):argv.index("--disallowedTools")])

    def test_review_lists_changed_files(self):
        self.rules({"style": "claude", "write": {"app.py": "print(1)\n"}})
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")])
        self.send(c, "build it")
        self.assertIn("(files changed: app.py)", self.calls("codex")[0]["argv"][-1])

    def test_reviewer_that_edits_is_flagged(self):
        self.rules({"style": "claude", "write": {"sneaky.txt": "x\n"}})
        c = self.chat(agents=[a("codex", "lead"), a("claude", "reviewer")])
        self.send(c, "build it")
        self.assertIn("changed files although its permission is Read",
                      self.replies(c, "claude")[0]["meta"]["warn"])

    def test_fix_round_after_fix_verdict(self):
        self.rules({"style": "codex", "reply": FIX})
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")], fix_rounds=1)
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)],
                         ["claude", "codex", "claude", "codex", "system"])
        self.assertIn("fix round 1 of 1", self.calls("claude")[1]["argv"][-1])
        self.assertIsNone(c["flow"])  # still FIX after the last allowed round: back to the user,
        note = self.replies(c)[-1]["text"]  # who says so, and how to go on
        self.assertIn("⏹ The workflow stopped with problems still open: Codex said VERDICT: FIX "
                      "after 1 automatic fix round", note)
        self.assertIn('Press 🔧 Fix it (or send "fix it") for another round: Claude fixes', note)
        srv.handoffs(c, [])
        self.assertEqual(len(self.calls()), 4)  # (the note itself wakes nobody)

    def test_no_note_when_it_ends_fixed(self):
        self.rules({"style": "claude", "if": "fix round", "reply": "Fixed it."},
                   {"style": "codex", "if": "Fixed it.", "reply": LGTM},
                   {"style": "codex", "reply": FIX})
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")], fix_rounds=1)
        self.send(c, "build it")
        self.assertNotIn("system", [m["who"] for m in self.replies(c)])

    def test_no_fix_round_when_switched_off_or_lgtm(self):
        for fix_rounds, reply in ((0, FIX), (2, LGTM), (2, "No verdict line at all")):
            with self.subTest(fix_rounds=fix_rounds, reply=reply):
                self.reset_calls()
                self.rules({"style": "codex", "reply": reply})
                c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")],
                              fix_rounds=fix_rounds)
                self.send(c, "build it")
                self.assertEqual(len(self.calls()), 2)

    def test_full_order_with_tester_and_reviewer(self):
        self.rules({"if": "Workflow · Tester", "reply": "All green.\nVERDICT: LGTM"},
                   {"if": "Workflow · Reviewer", "reply": LGTM})
        c = self.chat(agents=[a("claude", "reviewer"), a("claude", "tester"), a("codex", "lead")])
        self.send(c, "build it")
        self.assertEqual(self.order(), ["Codex", "Claude 2", "Claude 1"])

    def test_tester_changing_code_is_flagged(self):
        self.rules({"if": "Workflow · Tester", "write": {"app.py": "x\n", "tests/test_app.py": "y\n"},
                    "reply": "VERDICT: LGTM"})
        c = self.chat(agents=[a("codex", "lead"), a("claude", "tester")])
        self.send(c, "build it")
        self.assertEqual(self.replies(c, "claude")[0]["meta"]["warn"],
                         "the Tester changed non-test files: app.py")

    def test_one_agent_lead_and_tester_is_asked_twice(self):
        c = self.chat(agents=[a("claude", "lead", "tester"), "codex"])
        self.send(c, "build it")
        prompts = [r["argv"][-1] for r in self.calls("claude")]
        self.assertEqual(len(prompts), 2)
        self.assertIn("Workflow · Lead", prompts[0])
        self.assertTrue(prompts[1].startswith("(Workflow · Tester"), prompts[1])

    def test_participant_answers_directly_then_the_flow_runs(self):
        c = self.chat(agents=[a("claude", "lead"), "codex"])
        self.send(c, "build it")
        self.assertEqual(self.order(), ["Codex", "Claude"])
        self.assertNotIn("Workflow", self.calls("codex")[0]["argv"][-1])

    def test_mention_bypasses_the_flow(self):
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")])
        self.send(c, "@codex quick question")
        self.assertEqual([m["who"] for m in self.replies(c)], ["codex"])
        self.assertIsNone(c["flow"])


class FixItAndCommit(ChatTest):
    """🔧 Fix it after the workflow stopped on VERDICT: FIX, and the Lead's commit after all LGTM."""
    def stopped_on_fix(self, **kw):
        self.rules({"style": "codex", "reply": FIX})
        c = self.chat(agents=[a("claude", "planner"), a("claude", "lead"), a("codex", "reviewer")],
                      fix_rounds=0, **kw)
        self.send(c, "build it")
        srv.go_ahead(c)
        srv.worker(c)
        self.assertTrue(c.get("fixable"))
        self.assertIn("Press 🔧 Fix it", self.replies(c)[-1]["text"])
        self.reset_calls()
        return c

    def test_fix_it_is_a_round_without_a_new_plan(self):
        for start in (lambda c: srv.start_fix(c), lambda c: srv.post_user_message(c, "ok do a fix round"),
                      lambda c: srv.post_user_message(c, "@claude-2 fix what they found, and add a test")):
            with self.subTest():
                c = self.stopped_on_fix()
                start(c)
                srv.worker(c)
                self.assertEqual([caller(r) or r["style"] for r in self.calls()], ["Claude 2", "codex"])  # no Planner
                lead = self.calls()[0]["argv"][-1]
                self.assertIn("the user asked you to fix them", lead)
                self.assertIn("VERDICT: FIX", lead)  # (what the Reviewer found)
                self.assertEqual(c["messages"][-1]["who"], "system")  # still FIX: offered again
                self.assertTrue(c.get("fixable"))

    def test_anything_else_drops_the_offer(self):
        c = self.stopped_on_fix()
        self.send(c, "fix the login page too")  # (a new task: the whole workflow)
        self.assertFalse(c.get("fixable"))
        self.assertIn("(Workflow · Planner", self.calls()[0]["argv"][-1])
        self.assertRaises(ValueError, srv.start_fix, c)

    def test_lead_commits_after_everyone_passes(self):
        self.rules({"style": "claude", "if": "Workflow · Lead: do", "write": {"app.py": "x = 1\n"}},
                   {"style": "codex", "reply": LGTM})
        c = self.chat(agents=[a("claude", "lead"), a("codex", "tester"), a("codex", "reviewer")])
        self.send(c, "build it")
        work = self.calls("claude")[0]["argv"][-1]
        self.assertIn("Don't commit or push in this step", work)
        self.assertEqual([caller(r) for r in self.calls()], ["Claude", "Codex 1", "Codex 2", "Claude"])
        commit = self.calls("claude")[1]["argv"][-1]
        self.assertIn("(Workflow · Lead, commit: Codex 1 and Codex 2 checked the work", commit)
        self.assertIn("If nobody asked for one, reply exactly PASS", commit)
        self.assertEqual(self.replies(c)[-1]["meta"]["stage"], "commit")
        self.assertIsNone(c["flow"])

    def test_commit_when_it_passes_setting(self):
        self.rules({"style": "claude", "if": "Workflow · Lead: do", "write": {"app.py": "x = 1\n"}},
                   {"style": "codex", "reply": LGTM})
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")])
        c["auto_commit"] = True
        self.send(c, "build it")
        self.assertIn("turned on 📦 Commit when it passes, so commit it now",
                      self.calls("claude")[-1]["argv"][-1])

    def test_no_commit_step_without_changes_or_with_fix(self):
        for rules in ([{"style": "codex", "reply": LGTM}],  # nothing changed
                      [{"style": "claude", "write": {"app.py": "x = 1\n"}}, {"style": "codex", "reply": FIX}],
                      [{"style": "claude", "write": {"app.py": "x = 1\n"}},
                       {"style": "codex", "reply": "Looks fine, no verdict line."}]):
            with self.subTest(rules=rules):
                self.reset_calls()
                self.rules(*rules)
                c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")], fix_rounds=0)
                self.send(c, "build it")
                self.assertEqual([caller(r) for r in self.calls()], ["Claude", "Codex"])


class PlanPause(ChatTest):
    def make(self):
        return self.chat(agents=[a("claude", "planner"), a("claude", "lead"), a("codex", "reviewer")])

    def test_waits_for_ok_after_the_plan(self):
        c = self.make()
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude-1"])
        self.assertIn("(Workflow · Planner: propose", self.calls()[0]["argv"][-1])
        self.assertTrue(c["flow"]["waiting"])
        self.assertEqual(c["messages"][0]["status"],
                         {"claude-1": "done", "claude-2": "waiting", "codex": "waiting"})
        self.assertTrue(srv.go_ahead(c))
        srv.worker(c)
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude-1", "claude-2", "codex"])
        self.assertIn("following the plan above", self.calls()[1]["argv"][-1])
        self.assertEqual(c["messages"][0]["status"],
                         {"claude-1": "done", "claude-2": "done", "codex": "done"})
        self.assertIsNone(c["flow"])
        self.assertFalse(srv.go_ahead(c))

    def test_each_planning_turn_repeats_its_focus(self):
        self.rules({"if": "(Workflow · Planner, final plan", "reply": "FINAL"})
        c = self.chat(agents=[a("claude", "planner", focus="overall design and steps"),
                              a("codex", "planner", focus="security risks"),
                              a("claude", "critic", focus="cost and scope"), a("claude", "lead")])
        self.send(c, "build it")
        prompts = [r["argv"][-1] for r in self.calls()]
        self.assertEqual(len(prompts), 4)
        for p, focus in zip(prompts, ["overall design and steps", "security risks", "cost and scope"]):
            self.assertIn(f"Your focus: {focus}. Look at it from that angle.", p.split("(Workflow ·")[-1])
        self.assertNotIn("Look at it from that angle", prompts[3].split("(Workflow ·")[-1])  # (the final plan: all of it)
        self.rules()
        c = self.chat(agents=[a("claude", "planner"), a("claude", "lead")])
        self.send(c, "build it")
        self.assertNotIn("Your focus", self.calls()[-1]["argv"][-1].split("(Workflow ·")[-1])

    def test_planners_and_critics_take_turns_then_one_final_plan(self):
        self.rules({"if": "(Workflow · Planner, final plan", "reply": "FINAL: one plan"},
                   {"if": "(Workflow · Critic", "reply": "CRITIC: too big"},
                   {"if": "Build on it", "reply": "SECOND: add tests"},
                   {"if": "(Workflow · Planner: propose", "reply": "FIRST: 1. build"})
        c = self.chat(agents=[a("claude", "planner"), a("codex", "planner"), a("claude", "critic"),
                              a("claude", "lead")])
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)],
                         ["claude-1", "codex", "claude-2", "claude-1"])
        self.assertEqual(self.replies(c)[-1]["text"], "FINAL: one plan")
        prompts = [r["argv"][-1] for r in self.calls()]
        self.assertIn("then you write the final plan", prompts[0])
        self.assertIn("FIRST: 1. build", prompts[1])  # the second Planner read the first plan
        self.assertIn("Claude 1 proposed a plan above", prompts[1])
        self.assertIn("SECOND: add tests", prompts[2])  # the Critic read both
        self.assertIn("If an agent above asked you something, answer it", prompts[2])
        self.assertIn("Codex and Claude 2 added to the plan above", prompts[3])
        self.assertIn("CRITIC: too big", prompts[3])
        self.assertTrue(c["flow"]["waiting"])
        self.assertEqual(c["messages"][0]["status"]["claude-3"], "waiting")  # the Lead waits

    def test_the_team_order_is_the_turn_order(self):
        self.rules({"if": "(Workflow · Planner, final plan", "reply": "FINAL"},
                   {"if": "(Workflow · Critic", "reply": "CRITIC"},
                   {"if": "(Workflow · Planner", "reply": "PLAN"})
        # the Critic put first goes first; the first Planner still writes the final plan
        c = self.chat(agents=[a("codex", "critic"), a("claude", "planner"), a("claude", "planner"),
                              a("claude", "lead")])
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)],
                         ["codex", "claude-1", "claude-2", "claude-1"])
        prompts = [r["argv"][-1] for r in self.calls()]
        self.assertIn("challenge the user's latest request: risks", prompts[0])  # nothing above
        self.assertIn("propose a short, numbered plan", prompts[1])
        self.assertIn("CRITIC", prompts[1])  # the first Planner read the Critic
        self.assertIn("Take what the agents above said into account", prompts[1])

    def test_reordering_in_an_open_chat_changes_the_turns(self):
        self.rules({"if": "(Workflow · Planner, final plan", "reply": "FINAL"})
        c = self.chat(agents=[a("claude", "planner"), a("antigravity", "planner"),
                              a("codex", "critic"), a("claude", "lead")])
        srv.set_agents(c, [{"id": b, "roles": srv.agent(c, b)["roles"]}
                           for b in ["codex", "claude-1", "antigravity", "claude-2"]])
        self.assertEqual(srv.agent_ids(c), ["codex", "claude-1", "antigravity", "claude-2"])
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)],
                         ["codex", "claude-1", "antigravity", "claude-1"])

    def test_a_partial_update_keeps_the_order(self):
        c = self.make()
        srv.set_agents(c, [{"id": "codex", "roles": ["reviewer"]}])
        self.assertEqual(srv.agent_ids(c), ["claude-1", "claude-2", "codex"])

    def test_one_planner_alone_writes_no_second_plan(self):
        c = self.make()
        self.send(c, "build it")
        self.assertEqual(len(self.replies(c)), 1)
        self.assertNotIn("final plan", self.calls()[0]["argv"][-1])

    def test_no_final_plan_when_the_others_failed(self):
        self.rules({"if": "(Workflow · Critic", "exit": 1, "reply": "boom"})
        c = self.chat(agents=[a("claude", "planner"), a("codex", "critic"), a("claude", "lead")])
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude-1", "codex"])
        self.assertFalse(any("final plan:" in r["argv"][-1] for r in self.calls()))

    def test_stop_ends_the_turns(self):
        c = self.chat(agents=[a("claude", "planner"), a("codex", "critic"), a("claude", "lead")])
        srv.post_user_message(c, "build it")
        real = srv.ask

        def ask_then_stop(chat, bot, *args, **kw):
            out = real(chat, bot, *args, **kw)
            srv.halted.add(chat["id"])  # Stop pressed while the first one answered
            return out
        srv.ask = ask_then_stop
        try:
            srv.worker(c)
        finally:
            srv.ask = real
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude-1"])

    def test_team_member_asked_while_planning_answers_read_only(self):
        self.rules({"if": "(Workflow · Planner, final plan", "reply": "FINAL: Python it is"},
                   {"if": "(Workflow · planning:", "reply": "LEAD: Python, two days"},
                   {"if": "(Workflow · Critic", "reply": "@claude-2 Python or Go?\n@codex leads the review."},
                   {"if": "(Workflow · Planner: propose", "reply": "1. build it"})
        c = self.chat(agents=[a("claude", "planner"), a("claude", "lead"), a("codex", "reviewer"),
                              a("claude", "critic")])
        self.send(c, "build it")
        # Planner, Critic, then the Lead answers (the Reviewer was named, not asked), then the plan
        self.assertEqual([m["who"] for m in self.replies(c)],
                         ["claude-1", "claude-3", "claude-2", "claude-1"])
        lead = self.replies(c)[2]
        self.assertEqual((lead["meta"]["role"], lead["meta"]["stage"]), ("Lead", "plan"))
        argv = self.calls()[2]["argv"]
        self.assertIn("Claude 3 asked you something above", argv[-1])
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")  # read-only
        self.assertIn("LEAD: Python, two days", self.calls()[3]["argv"][-1])  # in the final plan
        self.assertTrue(c["flow"]["waiting"])
        self.assertEqual(c["messages"][0]["status"],  # the Lead still waits for your OK
                         {"claude-1": "done", "claude-2": "waiting", "codex": "waiting",
                          "claude-3": "done"})
        self.assertTrue(srv.go_ahead(c))
        srv.worker(c)
        self.assertEqual([m["who"] for m in self.replies(c)][4:], ["claude-2", "codex"])
        self.assertIn("(Workflow · Lead: do the work", self.calls()[4]["argv"][-1])

    def test_retry_of_an_answer_while_planning_asks_it_again(self):
        self.rules({"if": "(Workflow · planning:", "exit": 1, "reply": "boom"},
                   {"if": "(Workflow · Planner: propose", "reply": "@claude-2 Python or Go?"})
        c = self.chat(agents=[a("claude", "planner"), a("claude", "lead")])
        self.send(c, "build it")
        failed = len(c["messages"]) - 1
        self.assertEqual(c["messages"][failed]["who"], "claude-2")
        self.rules({"if": "(Workflow · planning:", "reply": "Python"})
        srv.retry(c, failed)
        srv.worker(c)
        self.assertEqual(self.replies(c)[-1]["text"], "Python")
        self.assertTrue(c["flow"]["waiting"])
        self.assertEqual(c["messages"][0]["status"]["claude-2"], "waiting")

    def full_team(self):
        return self.chat(agents=[a("claude", "planner"), a("claude", "lead"), a("codex", "tester"),
                                 a("claude", "reviewer"), a("codex", "critic")])

    def test_a_plain_question_skips_the_flow_and_everyone_answers(self):
        self.rules({"if": "found nothing to plan", "reply": "I run on the default model."},
                   {"if": "(Workflow · Planner: propose", "reply": "I'm on Opus.\n**NO PLAN**"})
        c = self.full_team()
        self.send(c, "which model are you using?")
        self.assertIn("end your reply with the line NO PLAN", self.calls()[0]["argv"][-1])
        first = self.replies(c)[0]
        self.assertEqual((first["who"], first["text"]), ("claude-1", "I'm on Opus."))
        self.assertTrue(first["meta"]["no_plan"])
        self.assertEqual([m["who"] for m in self.replies(c)[1:]],  # in team order
                         ["claude-2", "codex-1", "claude-3", "codex-2"])
        for m in self.replies(c)[1:]:
            self.assertEqual(m["text"], "I run on the default model.")
            self.assertNotIn("verdict", m.get("meta") or {})
        later = [r["argv"] for r in self.calls()[1:]]
        self.assertTrue(all("Claude 1 found nothing to plan" in x[-1] for x in later))
        self.assertFalse(any("Workflow · Lead" in x[-1] or "Workflow · Critic" in x[-1] for x in later))
        lead = next(x for r, x in zip(self.calls()[1:], later) if caller(r) == "Claude 2")
        self.assertEqual(lead[lead.index("--permission-mode") + 1], "dontAsk")  # read-only
        self.assertIsNone(c["flow"])
        self.assertEqual(set(c["messages"][0]["status"].values()), {"done"})

    def test_each_answers_a_question_from_its_roles_angle(self):
        self.rules({"if": "(Workflow · Planner: propose", "reply": "Ideas: diff mode.\nNO PLAN"})
        c = self.chat(agents=[a("claude", "planner"), a("claude", "lead", focus="backend"),
                              a("codex", "tester"), a("codex", "reviewer", "critic"), a("claude")])
        self.send(c, "what can we improve?")
        notes = {caller(r) or r["style"]: r["argv"][-1].split("found nothing to plan")[-1]
                 for r in self.calls()[1:]}
        self.assertIn("answer from your role's angle (as Lead: how much work each option is and what "
                      "you'd build first; your focus: backend)", notes["Claude 2"])
        self.assertIn("(as Tester: how you'd test it and what's risky or hard to test)", notes["Codex 1"])
        self.assertIn("as Critic: the weak spots", notes["Codex 2"])
        self.assertIn("as Reviewer: what could go wrong", notes["Codex 2"])
        self.assertNotIn("Claude 3", notes)  # (no role: it answers as usual, outside the flow)
        self.assertEqual({m["who"]: (m.get("meta") or {}).get("role") for m in self.replies(c)},
                         {"claude-1": "Planner", "claude-2": "Lead", "codex-1": "Tester",
                          "codex-2": "Reviewer + Critic", "claude-3": None})

    def test_a_task_still_gets_the_whole_flow(self):
        c = self.full_team()
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude-1", "codex-2", "claude-1"])
        self.assertTrue(c["flow"]["waiting"])

    def test_no_plan_is_not_offered_on_your_reply_to_a_waiting_plan(self):
        self.rules({"if": "(Workflow · Planner: propose", "reply": "1. build\nNO PLAN"})
        c = self.make()
        self.send(c, "build it")  # (new message: the offer stands, so it ends the flow)
        self.assertIsNone(c["flow"])
        self.rules()
        self.send(c, "build the login page")
        self.assertTrue(c["flow"]["waiting"])
        self.send(c, "what does step 2 mean?")
        self.assertNotIn("NO PLAN", self.calls()[-1]["argv"][-1])
        self.assertTrue(c["flow"]["waiting"])

    def test_reply_while_waiting_goes_back_to_the_planner(self):
        c = self.make()
        self.send(c, "build it")
        self.send(c, "use sqlite, not postgres")
        self.assertEqual([caller(r) for r in self.calls()], ["Claude 1", "Claude 1"])  # planner only
        self.assertTrue(c["flow"]["waiting"])
        self.assertEqual(c["messages"][2]["to"], ["claude-1"])

    def test_go_ahead_typed_or_clicked_is_the_ok(self):
        for text in ["go ahead", "OK, go ahead!", "@claude-1 Go ahead with this plan",
                     "looks good, start building", "lgtm"]:
            with self.subTest(text):
                self.reset_calls()
                c = self.make()
                self.send(c, "build it")
                srv.post_user_message(c, text, reply_to="claude-1" if "@" in text else None)
                srv.worker(c)
                self.assertEqual([m["who"] for m in self.replies(c)], ["claude-1", "claude-2", "codex"])
                self.assertEqual(c["messages"][2]["to"], [])  # (nobody answers the OK itself)
                self.assertIn("following the plan above", self.calls()[1]["argv"][-1])
                self.assertIsNone(c["flow"])

    def test_go_ahead_with_a_note_goes_ahead_and_the_lead_reads_it(self):
        for text in ["go ahead but use sqlite", "go . but use sqlite, not a public repo",
                     "@claude-1 Go (use sqlite)", "ok go, use sqlite"]:
            with self.subTest(text):
                self.reset_calls()
                c = self.make()
                self.send(c, "build it")
                self.send(c, text)
                self.assertEqual([m["who"] for m in self.replies(c)], ["claude-1", "claude-2", "codex"])
                self.assertIn(text, self.calls()[1]["argv"][-1])  # the Lead's turn
                self.assertIsNone(c["flow"])

    def test_other_replies_are_feedback(self):
        for text in ["go back to step 2", "start over with a smaller plan", "use sqlite",
                     "ok but change step 2 first", "don't go ahead yet"]:
            with self.subTest(text):
                self.reset_calls()
                c = self.make()
                self.send(c, "build it")
                self.send(c, text)
                self.assertEqual([caller(r) for r in self.calls()], ["Claude 1", "Claude 1"])
                self.assertTrue(c["flow"]["waiting"])

    def test_go_ahead_with_nothing_waiting_is_a_message(self):
        c = self.chat(agents=["claude"])
        self.send(c, "go ahead")
        self.assertEqual(self.replies(c)[-1]["who"], "claude")

    def test_mention_while_waiting_keeps_waiting(self):
        c = self.make()
        self.send(c, "build it")
        self.send(c, "@codex what do you think?")
        self.assertEqual(self.replies(c)[-1]["who"], "codex")
        self.assertTrue(c["flow"]["waiting"])

    def test_critic_alone_does_not_pause(self):
        c = self.chat(agents=[a("claude", "critic"), a("codex", "lead")])
        self.send(c, "build it")
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude", "codex"])
        self.assertIn("(Workflow · Critic:", self.calls("claude")[0]["argv"][-1])

    def test_new_flow_replaces_one_that_ran(self):
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")])
        self.send(c, "one")
        self.send(c, "two")
        self.assertEqual(len(self.calls()), 4)


class EditLock(ChatTest):
    def test_editors_take_turns_readers_dont_wait(self):
        times = self.folder + ".times"
        os.environ["FAKE_TIMES"] = times
        self.rules({"sleep": 0.4})
        try:
            c = self.chat(agents=[a("claude", level="work"), a("claude", level="work"),
                                  a("claude", level="read")])
            self.send(c, "hello")
            runs = {}
            for name in os.listdir(times):
                with open(os.path.join(times, name), encoding="utf-8") as f:
                    r = json.load(f)
                runs[caller(r)] = r
        finally:
            os.environ.pop("FAKE_TIMES")
            shutil.rmtree(times, ignore_errors=True)

        def overlap(x, y):
            return runs[x]["start"] < runs[y]["end"] and runs[y]["start"] < runs[x]["end"]
        self.assertFalse(overlap("Claude 1", "Claude 2"))
        self.assertTrue(overlap("Claude 3", "Claude 1") or overlap("Claude 3", "Claude 2"))


class Changes(ChatTest):
    def test_agent_is_told_when_its_role_changes(self):
        c = self.chat()
        self.send(c, "@codex hi")
        srv.set_agents(c, [{"id": "codex", "roles": ["reviewer"]}])
        self.send(c, "@codex again")
        prompt = self.calls("codex")[1]["argv"][-1]
        self.assertTrue(prompt.startswith("[System]: Your role, focus or permissions changed. "
                                          "Role: Reviewer. READ:"), prompt)
        self.send(c, "@codex third")
        self.assertNotIn("[System]", self.calls("codex")[2]["argv"][-1])


class Retry(ChatTest):
    def test_retry_failed_lead_continues_the_flow(self):
        self.rules({"style": "claude", "exit": 1})
        c = self.chat(agents=[a("claude", "lead"), a("codex", "reviewer")])
        self.send(c, "build it")
        self.assertEqual(c["messages"][0]["status"]["codex"], "skipped")
        self.rules()
        idx = next(i for i, m in enumerate(c["messages"]) if m["who"] == "claude")
        srv.worker(c, lambda: srv.retry(c, idx))
        self.assertEqual([m["who"] for m in self.replies(c)], ["claude", "claude", "codex"])


class OldChats(ChatTest):
    def test_mode_and_lead_become_roles_and_levels(self):
        cid = "oldchat00002"
        with open(srv.chat_path(cid), "w") as f:
            json.dump({"id": cid, "title": "old", "folder": self.folder, "mode": "talk",
                       "lead": "codex", "rounds": 0, "created": 0, "updated": 0, "messages": [],
                       "seen": {"claude": 0, "codex": 0}, "sessions": {"claude": None, "codex": None}}, f)
        srv.load_all()
        c = srv.chats.pop(cid)
        os.remove(srv.chat_path(cid))
        self.assertEqual([x["roles"] for x in c["agents"]], [["reviewer"], ["lead"]])
        self.assertEqual({b: srv.level_of(c, b) for b in srv.agent_ids(c)},
                         {"claude": "read", "codex": "read"})
        self.assertNotIn("mode", c)


if __name__ == "__main__":
    unittest.main()
