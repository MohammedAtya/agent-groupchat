"""An agent's model and reasoning effort: set per agent (also in an open chat), passed to its CLI,
and told to the agent, so it doesn't guess its model or send the user to /model."""
import json
import os
import threading
import time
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


CODEX_MODELS = {"models": [
    {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2-Sol", "visibility": "list"},
    {"slug": "gpt-6.2-astra", "display_name": "GPT-6.2-Astra", "visibility": "list"},
    {"slug": "gpt-6-sol", "display_name": "GPT-6-Sol", "visibility": "list"},
    {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list"},
    {"slug": "codex-auto-review", "display_name": "Codex Auto Review", "visibility": "hide"}]}


class TypedModelNames(ChatTest):
    """You type 'sol 6.2'; Codex needs 'gpt-6.2-sol'."""
    def setUp(self):
        super().setUp()
        self.cache = os.path.join(os.environ["CODEX_HOME"], "models_cache.json")
        with open(self.cache, "w", encoding="utf-8") as f:
            json.dump(CODEX_MODELS, f)
        self.addCleanup(os.remove, self.cache)

    def model(self, typed, adapter="codex"):
        return srv.parse_agents([{"adapter": adapter, "model": typed}])[0]["model"]

    def test_codex_lists_its_shown_models(self):
        self.assertEqual([m["id"] for m in srv.ADAPTERS["codex"].models()],
                         ["gpt-6.2-sol", "gpt-6.2-astra", "gpt-6-sol", "gpt-6-astra"])

    def test_part_of_a_name_finds_the_model(self):
        for typed in ["sol 6.2", "6.2 sol", "GPT-6.2-Sol", "gpt-6.2-sol", "Sol 6.2"]:
            with self.subTest(typed):
                self.assertEqual(self.model(typed), "gpt-6.2-sol")
        self.assertEqual(self.model("sol 6"), "gpt-6-sol")  # not 6.2: the numbers must match
        self.assertEqual(self.model("opus 5.5", "claude"), "claude-opus-5-5")
        self.assertEqual(self.model("opus", "claude"), "opus")

    def test_more_than_one_match_asks_to_pick(self):
        with self.assertRaisesRegex(ValueError, "'astra' could be gpt-6.2-astra, gpt-6-astra"):
            self.model("astra")

    def test_no_match(self):
        with self.assertRaisesRegex(ValueError, "Codex has no model 'sol 9'. Pick one from the list"):
            self.model("sol 9")
        self.assertEqual(self.model("gpt-7-nova"), "gpt-7-nova")  # newer than the list: as typed

    def test_in_an_open_chat_too(self):
        c = self.chat(agents=["codex"])
        srv.set_agents(c, [{"id": "codex", "roles": [], "model": "sol 6.2", "effort": "high"}])
        self.assertEqual(srv.agent(c, "codex")["model"], "gpt-6.2-sol")

    def test_no_list_no_guessing(self):
        os.remove(self.cache)
        self.addCleanup(lambda: open(self.cache, "w").close())  # (for the cleanup above)
        with self.assertRaisesRegex(ValueError, "looks wrong"):
            self.model("sol 6.2")


class AntigravityModels(unittest.TestCase):
    def test_reads_agy_models_output(self):
        from unittest import mock
        from agent_groupchat.adapters.antigravity import AntigravityAdapter
        out = ("Fetching available models...\n"
               "gemini-4-argon-high\tGemini 4 Argon (High)\n"
               "not a model line\n"
               "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n")
        ad = AntigravityAdapter()
        saved = dict(AntigravityAdapter._models)
        self.addCleanup(AntigravityAdapter._models.update, saved)
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=out)):
            ad._fetch_models()
        self.assertEqual(AntigravityAdapter._models["list"], [
            {"id": "gemini-4-argon-high", "name": "Gemini 4 Argon (High)"},
            {"id": "gemini-3.8-flash-low", "name": "Gemini 3.8 Flash (Low)"}])
        self.assertFalse(AntigravityAdapter._models["busy"])


class AntigravityChecksNames(ChatTest):
    """`agy` refuses a model it doesn't list, so the team panel does too."""
    LIST = [{"id": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"},
            {"id": "gemini-pro-orchestrator-argon", "name": "Orchestrator (Argon)"}]

    def setUp(self):
        super().setUp()
        from agent_groupchat.adapters.antigravity import AntigravityAdapter
        self.cache = AntigravityAdapter._models
        saved = dict(self.cache)
        self.addCleanup(self.cache.update, saved)
        self.cache.update(at=float("inf"), list=self.LIST, busy=False)

    def model(self, typed):
        return srv.parse_agents([{"adapter": "antigravity", "model": typed}])[0]["model"]

    def test_unlisted_name_is_refused_with_a_suggestion(self):
        with self.assertRaisesRegex(ValueError, "Antigravity has no model 'gemini-4-argon-high'. "
                                                "Did you mean gemini-4-neon-high"):
            self.model("gemini-4-argon-high")
        self.assertEqual(self.model("neon high"), "gemini-4-neon-high")

    def test_a_check_waits_for_the_list_still_loading(self):
        self.cache.update(at=0.0, list=[], busy=True)  # (fetching: the server just started)

        def loaded():
            time.sleep(0.2)
            self.cache.update(at=float("inf"), list=self.LIST, busy=False)
        threading.Thread(target=loaded).start()
        with self.assertRaisesRegex(ValueError, "has no model 'gemini-4-argon-high'"):
            self.model("gemini-4-argon-high")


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
        models = {a["id"]: a["models"] for a in json.loads(body)["adapters"]}
        self.assertIn({"id": "opus", "name": "Opus (latest)"}, models["claude"])


if __name__ == "__main__":
    unittest.main()
