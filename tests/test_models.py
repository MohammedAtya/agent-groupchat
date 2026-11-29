"""An agent's model and reasoning effort: set per agent (also in an open chat), passed to its CLI,
and told to the agent, so it doesn't guess its model or send the user to /model."""
import json
import unittest

from tests.helpers import ChatTest, srv
from tests.test_http import HttpBase


def flag(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


class Effort(ChatTest):
    def test_each_cli_gets_its_effort_flag(self):
        c = self.chat(agents=[{"adapter": "claude", "effort": "max"},
                              {"adapter": "codex", "model": "gpt-6.2-astra", "effort": "high"},
                              {"adapter": "antigravity", "effort": "low"}])
        self.send(c, "hi")
        self.assertEqual(flag(self.calls("claude")[-1]["argv"], "--effort"), "max")
        codex = self.calls("codex")[-1]["argv"]
        self.assertIn('model="gpt-6.2-astra"', codex)
        self.assertIn('model_reasoning_effort="high"', codex)
        self.assertEqual(flag(self.calls("antigravity")[-1]["argv"], "--effort"), "low")

    def test_no_effort_no_flag(self):
        c = self.chat(agents=["claude", "codex"])
        self.send(c, "hi")
        self.assertNotIn("--effort", self.calls("claude")[-1]["argv"])
        self.assertFalse(any("reasoning_effort" in x for x in self.calls("codex")[-1]["argv"]))

    def test_bad_effort_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no effort 'huge'"):
            srv.parse_agents([{"adapter": "codex", "effort": "huge"}])
        with self.assertRaisesRegex(ValueError, "has no effort setting"):
            srv.parse_agents([{"adapter": "gemini", "effort": "high"}])

    def test_saved_team_keeps_the_effort(self):
        team = srv.check_team({"name": "t", "agents": [{"adapter": "codex", "effort": "High"}]})
        self.assertEqual(team["agents"][0]["effort"], "high")


class ToldToTheAgent(ChatTest):
    def test_intro_says_what_it_runs_on_and_where_to_change_it(self):
        c = self.chat(agents=[{"adapter": "codex", "model": "gpt-6.2-astra", "effort": "high"},
                              "claude"])
        me = srv.intro("codex", c)
        self.assertIn("You run on the model gpt-6.2-astra with high reasoning effort.", me)
        self.assertIn("👥 Edit team panel", me)
        self.assertIn("CLI commands like /model", me)
        self.assertIn("model: gpt-6.2-astra, high effort", srv.intro("claude", c))  # the roster

    def test_default_model_is_called_the_cli_default(self):
        c = self.chat(agents=["codex"])
        self.assertIn("You run on your CLI's default model", srv.intro("codex", c))


class ChangeInAnOpenChat(ChatTest):
    def test_change_model_and_effort_then_the_agent_is_told(self):
        c = self.chat(agents=["claude", "codex"])
        self.send(c, "@codex hi")
        srv.set_agents(c, [{"id": "codex", "roles": [], "model": "gpt-6.2-astra", "effort": "high"}])
        self.assertEqual((srv.agent(c, "codex")["model"], srv.agent(c, "codex")["effort"]),
                         ("gpt-6.2-astra", "high"))
        self.send(c, "@codex again")
        argv = self.calls("codex")[-1]["argv"]
        self.assertIn('model_reasoning_effort="high"', argv)
        self.assertTrue(argv[-1].startswith(
            "[System]: The user changed your model settings. You run on the model gpt-6.2-astra "
            "with high reasoning effort."), argv[-1])
        self.assertNotIn("role, focus or permissions changed", argv[-1])
        self.send(c, "@codex once more")  # told once
        self.assertNotIn("[System]", self.calls("codex")[-1]["argv"][-1])

    def test_left_out_keeps_the_model(self):
        c = self.chat(agents=[{"adapter": "codex", "model": "gpt-6.2-astra", "effort": "high"}])
        srv.set_agents(c, [{"id": "codex", "roles": ["reviewer"]}])
        self.assertEqual(srv.agent(c, "codex")["model"], "gpt-6.2-astra")
        self.assertEqual(srv.agent(c, "codex")["effort"], "high")

    def test_back_to_the_default(self):
        c = self.chat(agents=[{"adapter": "codex", "model": "gpt-6.2-astra", "effort": "high"}])
        srv.set_agents(c, [{"id": "codex", "roles": [], "model": "", "effort": ""}])
        self.assertIsNone(srv.agent(c, "codex")["model"])
        self.assertIsNone(srv.agent(c, "codex")["effort"])

    def test_bad_effort_names_the_agent(self):
        c = self.chat(agents=["codex"])
        with self.assertRaisesRegex(ValueError, "^Codex: Codex has no effort 'huge'"):
            srv.set_agents(c, [{"id": "codex", "roles": [], "effort": "huge"}])


class OverHttp(HttpBase):
    def test_team_panel_saves_model_and_effort(self):
        c = self.chat(agents=["claude", "codex"])
        srv.chats[c["id"]] = c
        code, _ = self.req("POST", f"/api/chats/{c['id']}/agents",
                           {"agents": [{"id": "claude", "roles": [], "effort": "xhigh"},
                                       {"id": "codex", "roles": [], "model": "gpt-6.2-astra"}]})
        self.assertEqual(code, 200)
        self.assertEqual(srv.agent(c, "claude")["effort"], "xhigh")
        self.assertEqual(srv.agent(c, "codex")["model"], "gpt-6.2-astra")

    def test_page_learns_each_ais_efforts(self):
        _, body = self.req("GET", "/api/chats")
        ads = {a["id"]: a["efforts"] for a in json.loads(body)["adapters"]}
        self.assertIn("high", ads["codex"])
        self.assertEqual(ads["gemini"], [])


if __name__ == "__main__":
    unittest.main()
