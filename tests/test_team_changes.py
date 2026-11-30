"""Adding an agent to an open chat, or taking one out (👥 Edit team)."""
import unittest

from tests.helpers import ChatTest, srv


def a(adapter, *roles, **kw):
    return {"adapter": adapter, "roles": list(roles), **kw}


def keep(c, *ids):
    """The rows the page sends for agents that stay as they are."""
    return [{"id": b, "roles": srv.agent(c, b)["roles"]} for b in (ids or srv.agent_ids(c))]


class TeamTest(ChatTest):
    def who(self, c):
        """Who replied, without the joined/left notes."""
        return [m["who"] for m in self.replies(c) if m["who"] != "system"]


class AddAgent(TeamTest):
    def test_added_agent_gets_the_next_name_and_reads_the_chat_so_far(self):
        c = self.chat(agents=["claude", "codex"])
        self.send(c, "@claude what is 2+2?")
        srv.set_agents(c, keep(c) + [a("codex", "reviewer", model="gpt-6.2-astra", effort="high")])
        new = srv.agent(c, "codex-2")
        self.assertEqual((new["name"], new["roles"], new["model"], new["effort"]),
                         ("Codex 2", ["reviewer"], "gpt-6.2-astra", "high"))
        self.assertEqual(srv.agent_ids(c), ["claude", "codex", "codex-2"])
        self.assertEqual(c["messages"][-1]["who"], "system")
        self.assertIn("➕ Codex 2 joined the chat as Reviewer", c["messages"][-1]["text"])
        srv.worker(c)  # it owes no reply to what was said before it joined
        self.assertEqual(len([r for r in self.calls() if r["argv"][-1].count("2+2")]), 1)
        self.send(c, "@codex-2 hi")
        prompt = self.calls("codex")[-1]["argv"][-1]
        self.assertIn("[User]: @claude what is 2+2?", prompt)  # the history, on its first turn
        self.assertIn("You are Codex 2", prompt)  # (a new session: the intro)
        self.assertIn('model_reasoning_effort="high"', self.calls("codex")[-1]["argv"])

    def test_added_agent_in_its_place_in_the_order(self):
        c = self.chat(agents=["claude", "codex"])
        srv.set_agents(c, [a("antigravity"), *keep(c)])
        self.assertEqual(srv.agent_ids(c), ["antigravity", "claude", "codex"])

    def test_a_chosen_name(self):
        c = self.chat(agents=["claude"])
        srv.set_agents(c, keep(c) + [a("codex", name="Checker")])
        self.assertEqual(srv.agent(c, "checker")["name"], "Checker")
        with self.assertRaisesRegex(ValueError, "already an agent named Checker"):
            srv.set_agents(c, keep(c) + [a("claude", name="checker")])

    def test_numbering_after_copies(self):
        c = self.chat(agents=["claude", "claude"])
        srv.set_agents(c, keep(c) + [a("claude")])
        self.assertEqual([x["name"] for x in c["agents"]], ["Claude 1", "Claude 2", "Claude 3"])

    def test_bad_new_agent_changes_nothing(self):
        c = self.chat(agents=["claude"])
        with self.assertRaisesRegex(ValueError, "no effort"):
            srv.set_agents(c, [{"id": "claude", "roles": ["reviewer"]}, a("codex", effort="huge")])
        self.assertEqual(srv.agent_ids(c), ["claude"])
        self.assertEqual(srv.agent(c, "claude")["roles"], [])

    def test_compacted_chat_reads_from_the_summary(self):
        c = self.chat(agents=["claude"])
        self.send(c, "hello")
        srv.compact(c)
        summary = len(c["messages"]) - 1
        srv.set_agents(c, keep(c) + [a("codex")])
        self.assertEqual(c["seen"]["codex"], summary)

    def test_not_while_agents_work(self):
        c = self.chat(agents=["claude"])
        srv.workers[c["id"]] = object()
        try:
            with self.assertRaisesRegex(ValueError, "Wait until the agents have finished"):
                srv.set_agents(c, keep(c) + [a("codex")])
            srv.set_agents(c, [{"id": "claude", "roles": ["reviewer"]}])  # other changes still work
        finally:
            srv.workers.pop(c["id"])

    def test_the_flow_includes_a_new_lead(self):
        c = self.chat(agents=[a("claude", "planner"), a("codex", "reviewer")])
        srv.set_agents(c, keep(c) + [a("claude", "lead")])
        self.send(c, "build it")
        self.assertTrue(srv.go_ahead(c))
        srv.worker(c)
        self.assertEqual(self.who(c), ["claude", "claude-2", "codex"])


class RemoveAgent(TeamTest):
    def test_removed_agent_leaves_its_messages_and_name(self):
        c = self.chat(agents=["claude", "codex"])
        self.send(c, "hi")
        srv.set_agents(c, keep(c, "claude") + [{"id": "codex", "remove": True}])
        self.assertEqual(srv.agent_ids(c), ["claude"])
        self.assertTrue(any(m["who"] == "codex" for m in c["messages"]))
        self.assertEqual(srv.display(c, "codex"), "Codex")
        self.assertIn("➖ Codex left the chat", c["messages"][-1]["text"])
        self.send(c, "again")
        self.assertEqual(self.replies(c)[-1]["who"], "claude")
        self.assertEqual([m["who"] for m in self.replies(c)].count("codex"), 1)

    def test_its_id_and_name_are_not_reused(self):
        c = self.chat(agents=["claude", "codex"])
        srv.set_agents(c, keep(c, "claude") + [{"id": "codex", "remove": True}])
        srv.set_agents(c, keep(c) + [a("codex")])
        self.assertEqual(srv.agent_ids(c), ["claude", "codex-2"])
        self.assertEqual(srv.agent(c, "codex-2")["name"], "Codex 2")

    def test_waiting_plan_skips_it(self):
        c = self.chat(agents=[a("claude", "planner"), a("claude", "lead"), a("codex", "reviewer")])
        self.send(c, "build it")
        self.assertEqual(c["messages"][0]["status"]["codex"], "waiting")
        srv.set_agents(c, keep(c, "claude-1", "claude-2") + [{"id": "codex", "remove": True}])
        self.assertEqual(c["messages"][0]["status"]["codex"], "skipped")
        self.assertTrue(srv.go_ahead(c))
        srv.worker(c)
        self.assertEqual(self.who(c), ["claude-1", "claude-2"])

    def test_last_one_stays(self):
        c = self.chat(agents=["claude"])
        with self.assertRaisesRegex(ValueError, "at least one agent"):
            srv.set_agents(c, [{"id": "claude", "remove": True}])

    def test_no_retry_for_a_removed_agent(self):
        self.rules({"if": "", "exit": 1, "reply": "boom"})
        c = self.chat(agents=["claude", "codex"])
        self.send(c, "@codex hi")
        failed = len(c["messages"]) - 1
        self.rules()
        srv.set_agents(c, keep(c, "claude") + [{"id": "codex", "remove": True}])
        self.assertEqual(srv.retry_block(c, failed), "this agent was removed from the chat")

    def test_join_and_leave_notes_wake_nobody(self):
        c = self.chat(agents=["claude", "codex"])
        srv.set_agents(c, keep(c) + [a("claude")])  # the note names @claude-2
        srv.handoffs(c, [])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
