"""The hosted agent's approvals, budgets, settings saves and memory consent (review findings A1-A4, A7-A10).

Same harness as test_hub_gateway: the fake X9 (a fake ipmitool), a stub kvm-web sign-in and a scripted
Anthropic client. No hardware, network or API key is needed.
"""

import json
import threading
import time
import unittest
from unittest import mock

from test_hub_gateway import FakeConsole, GatewayCase, block, hosted, message  # noqa: F401


def call(call_id, name, **arguments):
    return block("tool_use", id=call_id, name=name, input=arguments)


class ApprovalCase(GatewayCase):
    def configure(self, **values):
        self.service.agents.config.update({"PROVIDER": "anthropic", "API_KEY": "sk-ant-test", **values})

    def chat(self, text, conversation=None, **options):
        return self.service.agents.chat(text, conversation, user=options.pop("user", "bob"), wait=True, **options)

    def results(self, request=-1):
        """The tool results the model was sent in a request: [(is_error, text)]."""
        return [(item.get("is_error", False), item["content"][0]["text"])
                for item in self.anthropic.requests[request]["messages"][-1]["content"]]

    def recorded_calls(self):
        """Patch the hub's tool calls to only record them: [(name, arguments)]."""
        calls = []
        patcher = mock.patch.object(self.service.agents.hub, "call",
                                    side_effect=lambda name, args, caller=None: calls.append((name, args))
                                    or ({"ok": True}, []))
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls


class DeclineIsFinalTest(ApprovalCase):
    """A1: a recorded decline stays a decline, whatever the policy is by the time the run resumes."""

    def test_a_decline_stays_final_when_the_policy_is_relaxed(self):
        self.configure(ACCESS="control", CONFIRM="control")
        self.anthropic.replies = [message(call("t1", "power", server="x9-lab", action="soft"), stop="tool_use"),
                                  message(block("text", text="Left it on."))]
        waiting = self.chat("Shut down x9-lab")
        self.assertEqual(waiting["awaiting"]["name"], "power")
        self.service.agents.config.update({"CONFIRM": "never"})
        self.service.agents.decide(waiting["id"], False, user="alice", wait=True)
        self.assertEqual(self.work.read_state()["power"], "on")
        [(error, text)] = self.results()
        self.assertTrue(error)
        self.assertIn("declined", text)

    def test_a_decline_stays_final_and_an_approval_yields_to_tightened_settings(self):
        self.configure(ACCESS="control", CONFIRM="destructive")
        self.anthropic.replies = [message(call("t1", "power", server="x9-lab", action="off"), stop="tool_use"),
                                  message(block("text", text="Left it on."))]
        waiting = self.chat("Power off x9-lab")
        self.assertEqual(waiting["awaiting"]["name"], "power")
        self.service.agents.config.update({"CONFIRM": "control"})
        self.service.agents.decide(waiting["id"], False, user="alice", wait=True)
        self.assertEqual(self.work.read_state()["power"], "on")
        self.assertIn("declined", self.results()[0][1])
        # An approval covers the stricter policy, but not access that was taken away meanwhile.
        self.anthropic.replies = [message(call("t2", "power", server="x9-lab", action="off"), stop="tool_use"),
                                  message(block("text", text="Could not."))]
        waiting = self.chat("Power off x9-lab after all", waiting["id"])
        self.service.agents.config.update({"ACCESS": "read"})
        self.service.agents.decide(waiting["id"], True, user="alice", wait=True)
        self.assertEqual(self.work.read_state()["power"], "on")
        [(error, text)] = self.results()
        self.assertTrue(error)
        self.assertIn("limited to access=read", text)


class ProposalBindingTest(ApprovalCase):
    """A2: an approval is for one server-issued proposal, bound to the exact call, used once."""

    def test_calls_sharing_an_id_run_nothing_and_ask_nothing(self):
        self.configure(ACCESS="control", CONFIRM="control")
        calls = self.recorded_calls()
        self.anthropic.replies = [message(call("same", "identify_led", server="x9-lab", seconds=5),
                                          call("same", "identify_led", server="x9-lab", force=True), stop="tool_use"),
                                  message(block("text", text="Nothing ran."))]
        done = self.chat("Blink, then force the LED on")
        self.assertIsNone(done["awaiting"])
        self.assertEqual(calls, [])
        self.assertTrue(all(error and "same id" in text for error, text in self.results()))

    def test_each_call_gets_its_own_proposal_and_approval(self):
        self.configure(ACCESS="control", CONFIRM="control")
        calls = self.recorded_calls()
        self.anthropic.replies = [message(call("a", "identify_led", server="x9-lab", seconds=5),
                                          call("b", "identify_led", server="x9-lab", force=True), stop="tool_use"),
                                  message(block("text", text="Blinked only."))]
        agents = self.service.agents
        first = self.chat("Blink, then force the LED on")["awaiting"]
        self.assertTrue(first["id"].startswith("p") and len(first["id"]) > 16)
        self.assertEqual(first["digest"], hosted.call_digest("identify_led", {"server": "x9-lab", "seconds": 5}))
        conversation_id = agents.list()[0]["id"]
        second = agents.decide(conversation_id, True, user="alice", wait=True, proposal=first["id"],
                               digest=first["digest"])["awaiting"]
        self.assertNotEqual((second["id"], second["digest"]), (first["id"], first["digest"]))
        self.assertEqual(calls, [("identify_led", {"server": "x9-lab", "seconds": 5})])
        # The first approval does not carry over to the second proposal, nor can it be replayed on it.
        with self.assertRaises(hosted.AgentConflict):
            agents.decide(conversation_id, True, user="alice", wait=True, proposal=first["id"], digest=first["digest"])
        with self.assertRaises(hosted.AgentConflict):
            agents.decide(conversation_id, True, user="alice", wait=True, proposal=second["id"], digest=first["digest"])
        agents.decide(conversation_id, False, user="alice", wait=True, proposal=second["id"], digest=second["digest"])
        self.assertEqual(len(calls), 1)

    def test_an_approval_is_spent_on_the_call_it_names(self):
        self.configure(ACCESS="control", CONFIRM="control")
        calls = self.recorded_calls()
        self.anthropic.replies = [message(call("a", "identify_led", server="x9-lab", seconds=5), stop="tool_use"),
                                  message(block("text", text="Done."))]
        waiting = self.chat("Blink the LED")
        conversation = self.service.agents.get(waiting["id"])
        # Should the waiting call change after it was shown, the approval no longer matches it.
        conversation.pending["calls"][0]["arguments"]["force"] = True
        self.service.agents.decide(waiting["id"], True, user="alice", wait=True)
        self.assertEqual(calls, [])
        self.assertIn("does not match", self.results()[0][1])


class DecisionApiTest(ApprovalCase):
    """A3: the Hub page's decision names the card (proposal and digest) with a literal boolean."""

    OPERATOR = {"Cookie": "session=op"}

    def waiting_on_two_cards(self):
        self.configure(ACCESS="control", CONFIRM="control")
        self.calls = self.recorded_calls()
        self.anthropic.replies = [message(call("a", "identify_led", server="x9-lab", seconds=5),
                                          call("b", "identify_led", server="x9-lab", force=True), stop="tool_use"),
                                  message(block("text", text="Done."))]
        return self.chat("Blink, then force the LED on")

    def decide(self, body, headers=None):
        return self.json_request("POST", "/hub/api/agent/decide", body, headers or self.OPERATOR)

    def card(self, conversation_id):
        return self.json_request("GET", f"/hub/api/agent/conversations/{conversation_id}", headers=self.OPERATOR)[1][
            "awaiting"]

    def test_a_stale_tab_and_a_replay_cannot_decide_the_next_card(self):
        waiting = self.waiting_on_two_cards()
        first = waiting["awaiting"]
        body = {"conversation": waiting["id"], "proposal": first["id"], "digest": first["digest"], "approve": True}
        self.assertEqual(self.decide(body)[0], 200)
        second = self.wait_for(lambda: self.card(waiting["id"]))
        self.assertNotEqual(second["id"], first["id"])
        # The same click again (a replay), and a second tab still showing the first card, both approving.
        status, reply = self.decide(body)
        self.assertEqual(status, 409)
        self.assertIn("out of date", reply["error"])
        self.assertEqual(self.decide(dict(body, approve=False))[0], 409)
        self.assertEqual(self.card(waiting["id"])["id"], second["id"])
        self.assertEqual(len(self.calls), 1)
        # The card actually shown decides it.
        status, _ = self.decide({"conversation": waiting["id"], "proposal": second["id"], "digest": second["digest"],
                                 "approve": False})
        self.assertEqual(status, 200)
        self.wait_for(lambda: not self.json_request("GET", f"/hub/api/agent/conversations/{waiting['id']}",
                                                    headers=self.OPERATOR)[1]["busy"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.decide(body)[0], 409)  # nothing is waiting any more

    def test_missing_fields_and_wrong_types_are_refused(self):
        waiting = self.waiting_on_two_cards()
        card = waiting["awaiting"]
        good = {"conversation": waiting["id"], "proposal": card["id"], "digest": card["digest"], "approve": True}
        for broken in ({key: value for key, value in good.items() if key != "proposal"},
                       {key: value for key, value in good.items() if key != "digest"},
                       {key: value for key, value in good.items() if key != "approve"},
                       dict(good, approve="true"), dict(good, approve=1), dict(good, approve="false"),
                       dict(good, approve=None), dict(good, proposal=7), dict(good, digest=""),
                       {key: value for key, value in good.items() if key != "conversation"},
                       dict(good, conversation=[waiting["id"]])):
            status, reply = self.decide(broken)
            self.assertEqual(status, 400, broken)
            self.assertIn("error", reply)
        self.assertEqual(self.card(waiting["id"])["id"], card["id"])
        self.assertEqual(self.calls, [])
        with self.assertRaisesRegex(hosted.AgentError, "true or false"):
            self.service.agents.decide(waiting["id"], "yes", user="alice", wait=True)
        self.assertEqual(self.decide(good)[0], 200)


class DelayedReplyTest(ApprovalCase):
    """A4: what changes while the model is thinking applies to the call it then makes."""

    def delay_first_reply(self):
        """The first model request waits until released; returns (entered, release)."""
        entered, release = threading.Event(), threading.Event()
        stream = self.anthropic.stream

        def delayed(**params):
            if not entered.is_set():
                entered.set()
                release.wait(20)
            return stream(**params)

        self.anthropic.beta.messages.stream = delayed
        return entered, release

    def start_power_chat(self, cookie="session=op"):
        self.configure(ACCESS="control", CONFIRM="never")
        self.anthropic.replies = [message(call("t1", "power", server="x9-lab", action="soft"), stop="tool_use"),
                                  message(block("text", text="Done."))]
        entered, release = self.delay_first_reply()
        status, started = self.json_request("POST", "/hub/api/agent/chat", {"message": "Shut down x9-lab"},
                                            {"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertTrue(entered.wait(20))
        return started["id"], release

    def finish(self, conversation_id, release):
        """Release the model's reply and wait for the run to end."""
        release.set()
        agents = self.service.agents
        self.wait_for(lambda: not agents.get(conversation_id).busy)

    def finished_results(self, conversation_id, release):
        self.finish(conversation_id, release)
        return self.results()

    def test_a_person_removed_during_the_reply_stops_the_change(self):
        conversation_id, release = self.start_power_chat()
        with mock.patch.dict(FakeConsole.USERS):
            del FakeConsole.USERS["session=op"]
            [(error, text)] = self.finished_results(conversation_id, release)
        self.assertTrue(error)
        self.assertIn("session", text)
        self.assertEqual(self.work.read_state()["power"], "on")

    def test_a_role_lowered_during_the_reply_stops_the_change(self):
        conversation_id, release = self.start_power_chat()
        with mock.patch.dict(FakeConsole.USERS, {"session=op": {"user": "bob", "role": "viewer"}}):
            [(error, text)] = self.finished_results(conversation_id, release)
        self.assertTrue(error)
        self.assertIn("viewer role", text)
        self.assertEqual(self.work.read_state()["power"], "on")

    def test_turning_the_agent_off_during_the_reply_stops_the_change(self):
        conversation_id, release = self.start_power_chat()
        self.service.agents.config.update({"PROVIDER": "off"})
        self.finish(conversation_id, release)
        self.assertEqual(self.work.read_state()["power"], "on")
        events = self.service.agents.get(conversation_id).events
        tool = next(event for event in events if event["type"] == "tool")
        self.assertIn("turned off", tool["summary"])
        self.assertEqual(len(self.anthropic.requests), 1)  # and no further model turn
        self.assertIn("turned off", events[-1]["text"])

    def test_access_reduced_during_the_reply_stops_the_change(self):
        conversation_id, release = self.start_power_chat()
        self.service.agents.config.update({"ACCESS": "read"})
        [(error, text)] = self.finished_results(conversation_id, release)
        self.assertTrue(error)
        self.assertIn("limited to access=read", text)
        self.assertEqual(self.work.read_state()["power"], "on")

    def test_a_policy_tightened_during_the_reply_asks_first(self):
        conversation_id, release = self.start_power_chat()
        self.service.agents.config.update({"CONFIRM": "control"})
        release.set()
        awaiting = self.wait_for(lambda: self.service.agents.get(conversation_id).awaiting)
        self.assertEqual(awaiting["name"], "power")
        self.assertEqual(self.work.read_state()["power"], "on")

    def test_unchanged_settings_still_run(self):
        conversation_id, release = self.start_power_chat()
        [(error, _)] = self.finished_results(conversation_id, release)
        self.assertFalse(error)
        self.assertEqual(self.work.read_state()["power"], "off")


class JobBudgetTest(ApprovalCase):
    """A7: a job's turns, tool calls and working time are not refilled when an approval resumes it."""

    def test_two_approvals_with_a_one_turn_limit(self):
        self.configure(ACCESS="control", CONFIRM="control", MAX_STEPS="1")
        calls = self.recorded_calls()
        self.anthropic.replies = [message(call("a", "identify_led", server="x9-lab", seconds=5),
                                          call("b", "identify_led", server="x9-lab", force=True), stop="tool_use"),
                                  message(call("c", "identify_led", server="x9-lab", seconds=0), stop="tool_use"),
                                  message(block("text", text="Done."))]
        agents = self.service.agents
        waiting = self.chat("Blink, then force the LED on")
        waiting = agents.decide(waiting["id"], True, user="alice", wait=True)
        self.assertEqual(waiting["awaiting"]["name"], "identify_led")
        done = agents.decide(waiting["id"], True, user="alice", wait=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.anthropic.requests), 1)
        self.assertIsNone(done["awaiting"])
        self.assertEqual(done["events"][-1]["text"], "stopped after 1 model turns (MAX_STEPS)")
        # A person's new message starts a new job with a full budget.
        self.anthropic.replies = [message(block("text", text="Hello."))]
        self.assertEqual(self.chat("hello", waiting["id"])["events"][-1]["text"], "Hello.")

    def test_tool_calls_are_budgeted_per_job(self):
        self.configure(ACCESS="read", MAX_STEPS="1")
        self.anthropic.replies = [message(*[call(f"r{i}", "list_servers") for i in range(3)], stop="tool_use")]
        with mock.patch.object(hosted, "TOOL_CALLS_PER_TURN", 2):
            self.chat("List the servers three times")
        results = self.service.agents.list()[0]
        events = [e for e in self.service.agents.get(results["id"]).events if e["type"] == "tool"]
        self.assertEqual([e["ok"] for e in events], [True, True, False])
        self.assertIn("used all its tool calls", events[-1]["summary"])

    def test_working_time_carries_over_an_approval(self):
        self.configure(ACCESS="control", CONFIRM="control")
        calls = self.recorded_calls()
        self.anthropic.replies = [message(call("a", "identify_led", server="x9-lab", seconds=5), stop="tool_use"),
                                  message(block("text", text="Done."))]
        waiting = self.chat("Blink the LED")
        job = self.service.agents.get(waiting["id"]).job
        self.assertGreater(job["used"], 0)
        self.assertIsNone(job["since"])  # waiting for a person is not counted
        job["used"] = job["seconds"] + 1  # as if the work before the approval had taken all the time
        done = self.service.agents.decide(waiting["id"], True, user="alice", wait=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.anthropic.requests), 1)
        self.assertIn("minutes of work", done["events"][-1]["text"])


class SettingsSaveTest(ApprovalCase):
    """A9: settings saves are serialized, atomic and refuse a stale revision."""

    ADMIN = {"Cookie": "session=admin"}

    def test_a_chat_save_and_an_admin_save_racing_both_land(self):
        self.configure(ACCESS="control", CONFIRM="never")
        config = self.service.agents.config
        validate = hosted.AgentConfig.validate

        def slow(self, values):
            time.sleep(0.3)  # both writers have read the file before either writes
            return validate(self, values)

        errors = []

        def run(work):
            try:
                work()
            except Exception as error:  # reported below
                errors.append(error)

        chat_save = lambda: self.service.agents._hub_tool(  # noqa: E731 (the agent's change_hub_settings)
            "change_hub_settings", {"changes": {"WATCH_INTERVAL_MIN": "15"}}, "hosted-agent")
        admin_save = lambda: self.json_request("PUT", "/hub/api/agent", {"SUMMARY_AUTO": "0"}, self.ADMIN)  # noqa: E731
        with mock.patch.object(hosted.AgentConfig, "validate", slow):
            threads = [threading.Thread(target=run, args=(work,)) for work in (chat_save, admin_save)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        self.assertEqual(errors, [])
        saved = config.load()
        self.assertEqual((saved["WATCH_INTERVAL_MIN"], saved["SUMMARY_AUTO"]), ("15", "0"))
        self.assertEqual([path.name for path in config.path.parent.iterdir() if path.suffix == ".tmp"], [])

    def test_a_stale_save_gets_a_conflict(self):
        self.configure()
        config = self.service.agents.config
        _, state = self.json_request("GET", "/hub/api/agent", headers=self.ADMIN)
        loaded = state["config"]["REVISION"]
        self.assertEqual(loaded, config.load()["REVISION"])
        # Someone else (the agent from chat) saves first; the page's save from the old form is refused.
        config.update({"WATCH_INTERVAL_MIN": "15"})
        status, reply = self.json_request("PUT", "/hub/api/agent", {"WATCH_INTERVAL_MIN": "0", "REVISION": loaded},
                                          self.ADMIN)
        self.assertEqual(status, 409)
        self.assertIn("changed elsewhere", reply["error"])
        self.assertEqual(config.load()["WATCH_INTERVAL_MIN"], "15")
        with self.assertRaises(hosted.AgentConflict):
            config.update({"EFFORT": "high"}, revision=loaded)
        # Saving from the current revision works and returns the next one.
        current = config.load()["REVISION"]
        status, reply = self.json_request("PUT", "/hub/api/agent", {"WATCH_INTERVAL_MIN": "5", "REVISION": current},
                                          self.ADMIN)
        self.assertEqual(status, 200)
        self.assertEqual(reply["config"]["REVISION"], config.load()["REVISION"])
        self.assertNotEqual(reply["config"]["REVISION"], current)
        self.assertNotIn("REVISION", config.path.read_text())


class ScopesTest(ApprovalCase):
    """A8: what the Hub page says the agent may do, per scope."""

    def test_the_scopes_say_what_is_allowed(self):
        self.configure(ACCESS="control", CONFIRM="never", WATCH_INTERVAL_MIN="15")
        _, state = self.json_request("GET", "/hub/api/agent", headers={"Cookie": "session=op"})
        scopes = {scope["scope"]: " ".join(scope["lines"]) for scope in state["scopes"]}
        self.assertEqual(list(scopes), ["chat", "timer", "event"])
        self.assertNotIn("autonomous", json.dumps(state["scopes"]))
        self.assertIn("access=control", scopes["chat"])
        self.assertIn("waits for an admin before changing the providers", scopes["chat"].lower())
        self.assertIn("Every 15 minutes: read-only", scopes["timer"])
        self.assertIn("read-only", scopes["event"])
        self.assertIn("always wait for a person", scopes["event"])
        self.assertNotIn("ROUTINE_CLEAR_GRANT", scopes["event"])
        # A standing grant elsewhere shows with the event runs.
        with mock.patch.object(self.service.routine.config, "load", return_value={"ROUTINE_CLEAR_GRANT": "1"}):
            _, state = self.json_request("GET", "/hub/api/agent", headers={"Cookie": "session=op"})
        self.assertIn("ROUTINE_CLEAR_GRANT", " ".join(state["scopes"][-1]["lines"]))
        self.configure(PROVIDER="off")
        self.assertEqual([scope["scope"] for scope in hosted.effective_scopes(self.service.agents.config.load())],
                         ["all"])


class MemoryConsentTest(ApprovalCase):
    """A10: consent to notes covers the conversation; background runs never write memory."""

    def test_background_runs_never_write_memory(self):
        self.configure(ACCESS="full", CONFIRM="never")
        agents = self.service.agents
        note = lambda i: message(call(f"m{i}", "remember", note="junk"), stop="tool_use")  # noqa: E731
        self.anthropic.replies = [note(1), message(block("text", text="OK all healthy"))]
        agents.watch_once()
        self.anthropic.replies = [note(2), message(block("text", text="HEADLINE: fine."))]
        agents.run_once("summary", "Summarize")
        for conversation in agents.list():
            tool = next(e for e in agents.get(conversation["id"]).events if e["type"] == "tool")
            self.assertIn("only in a chat with a person", tool["summary"])
        self.assertEqual(agents.memory.list(), [])

    def test_notes_after_any_tool_output_in_the_conversation_wait_for_a_person(self):
        self.configure(CONFIRM="never")
        self.anthropic.replies = [message(call("r1", "list_servers"), stop="tool_use"),
                                  message(block("text", text="One server."))]
        first = self.chat("What servers are there?")
        self.anthropic.replies = [message(call("m1", "remember", note="x9-lab is the build farm"), stop="tool_use"),
                                  message(block("text", text="Saved."))]
        later = self.chat("remember that x9-lab is the build farm", first["id"])
        self.assertEqual(later["awaiting"]["name"], "remember")
        self.service.agents.decide(later["id"], True, user="bob", wait=True)
        self.assertEqual([n["note"] for n in self.service.agents.memory.list()], ["x9-lab is the build farm"])


class CombinedWorkflowTest(ApprovalCase):
    """AG06: approval invariants exercised together across one job and a restart."""

    OPERATOR = {"Cookie": "session=op"}
    ADMIN = {"Cookie": "session=admin"}

    def decide(self, body, headers=None):
        return self.json_request("POST", "/hub/api/agent/decide", body, headers or self.OPERATOR)

    def card(self, conversation_id):
        return self.json_request("GET", f"/hub/api/agent/conversations/{conversation_id}", headers=self.OPERATOR)[1][
            "awaiting"]

    def test_single_workflow_enforces_binding_budget_policy_decline_and_memory(self):
        self.configure(ACCESS="control", CONFIRM="control", MAX_STEPS="1")
        calls = self.recorded_calls()
        agents = self.service.agents

        # Unattended background runs never write memory, even if the model calls remember.
        self.anthropic.replies = [message(call("w1", "remember", note="unattended-note"), stop="tool_use"),
                                  message(block("text", text="OK all healthy"))]
        agents.watch_once()
        self.assertEqual(agents.memory.list(), [])
        watch = agents.get(agents.list()[0]["id"])
        watch_tool = next(event for event in watch.events if event["type"] == "tool")
        self.assertIn("only in a chat with a person", watch_tool["summary"])

        # Turn 1: duplicate provider call IDs with distinct arguments run nothing and ask nothing.
        requests_before_chat = len(self.anthropic.requests)
        self.anthropic.replies = [message(call("dup", "identify_led", server="x9-lab", seconds=5),
                                          call("dup", "identify_led", server="x9-lab", force=True), stop="tool_use")]
        status, first_turn = self.json_request("POST", "/hub/api/agent/chat",
                                               {"message": "Blink, then force the LED on"}, self.OPERATOR)
        self.assertEqual(status, 200)
        conversation_id = first_turn["id"]
        self.wait_for(lambda: not agents.get(conversation_id).busy)
        self.assertIsNone(agents.get(conversation_id).awaiting)
        self.assertEqual(calls, [])
        dup_tools = [event for event in agents.get(conversation_id).events if event["type"] == "tool"]
        self.assertEqual(len(dup_tools), 2)
        self.assertTrue(all(not event["ok"] and "same id" in event["summary"] for event in dup_tools))

        # Turn 2: two distinct LED calls plus a trailing remember call on a one-turn budget.
        self.anthropic.replies = [message(call("c1", "identify_led", server="x9-lab", seconds=5),
                                          call("c2", "identify_led", server="x9-lab", force=True),
                                          call("m1", "remember", note="should-not-save"), stop="tool_use")]
        status, _ = self.json_request("POST", "/hub/api/agent/chat",
                                      {"message": "Blink, force, then remember", "conversation": conversation_id},
                                      self.OPERATOR)
        self.assertEqual(status, 200)
        first = self.wait_for(lambda: self.card(conversation_id))
        conversation = agents.get(conversation_id)
        job = conversation.job
        self.assertEqual((job["turns"], job["tool_calls"]), (0, hosted.TOOL_CALLS_PER_TURN))
        banked = job["used"]
        self.assertGreater(banked, 0)
        self.assertIsNone(job["since"])

        # Literal boolean checks and outdated digest are refused without running anything.
        first_body = {"conversation": conversation_id, "proposal": first["id"], "digest": first["digest"],
                      "approve": True}
        for bad_approve in ("true", "yes", 1):
            status, reply = self.decide(dict(first_body, approve=bad_approve))
            self.assertEqual(status, 400, bad_approve)
            self.assertIn("error", reply)
        with self.assertRaisesRegex(hosted.AgentError, "true or false"):
            agents.decide(conversation_id, "true", user="bob", wait=True,
                          proposal=first["id"], digest=first["digest"])
        status, _ = self.decide(dict(first_body, digest="0" * 32))
        self.assertEqual(status, 409)
        self.assertEqual(self.card(conversation_id)["id"], first["id"])
        self.assertEqual(calls, [])

        # Widening saved settings while paused does not widen the resumed job or skip approval on card 2.
        agents.config.update({"ACCESS": "full", "CONFIRM": "never"})
        self.assertEqual(self.decide(first_body)[0], 200)
        second = self.wait_for(lambda: (c := self.card(conversation_id)) and c["id"] != first["id"] and c)
        self.assertEqual(calls, [("identify_led", {"server": "x9-lab", "seconds": 5})])
        self.assertEqual(job["turns"], 0)
        self.assertEqual(job["tool_calls"], hosted.TOOL_CALLS_PER_TURN - 1)
        self.assertGreaterEqual(job["used"], banked)
        self.assertIsNone(job["since"])
        self.assertEqual((job["values"]["ACCESS"], job["values"]["CONFIRM"]), ("control", "control"))

        # Replaying card 1's decision or its digest against card 2 is refused.
        self.assertEqual(self.decide(first_body)[0], 409)
        self.assertEqual(self.decide({"conversation": conversation_id, "proposal": second["id"],
                                      "digest": first["digest"], "approve": True})[0], 409)
        self.assertEqual(len(calls), 1)

        # Declining card 2 stays terminal even though CONFIRM is now "never"; remember still asks.
        second_body = {"conversation": conversation_id, "proposal": second["id"], "digest": second["digest"],
                       "approve": False}
        self.assertEqual(self.decide(second_body)[0], 200)
        third = self.wait_for(lambda: (c := self.card(conversation_id)) and c["name"] == "remember" and c)
        self.assertEqual(len(calls), 1)
        self.assertEqual(agents.memory.list(), [])
        self.assertEqual(self.decide(dict(second_body, approve=True))[0], 409)
        self.assertEqual(job["tool_calls"], hosted.TOOL_CALLS_PER_TURN - 1)

        # Revoking the requester's session stops the trailing memory write even if an admin approves it.
        with mock.patch.dict(FakeConsole.USERS):
            del FakeConsole.USERS["session=op"]
            status, _ = self.decide({"conversation": conversation_id, "proposal": third["id"],
                                     "digest": third["digest"], "approve": True}, headers=self.ADMIN)
            self.assertEqual(status, 200)
            self.wait_for(lambda: not conversation.busy)

        self.assertEqual(calls, [("identify_led", {"server": "x9-lab", "seconds": 5})])
        self.assertEqual(agents.memory.list(), [])
        self.assertEqual((job["turns"], job["tool_calls"]), (0, hosted.TOOL_CALLS_PER_TURN - 1))
        self.assertEqual(len(self.anthropic.requests) - requests_before_chat, 2)
        self.assertEqual(conversation.events[-1]["text"], "stopped after 1 model turns (MAX_STEPS)")
        tool_events = [event for event in conversation.events if event["type"] == "tool"]
        self.assertIn("declined", tool_events[-2]["summary"])
        self.assertIn("session", tool_events[-1]["summary"])
        for stale in (first_body, second_body, {"conversation": conversation_id, "proposal": third["id"],
                                                "digest": third["digest"], "approve": True}):
            self.assertEqual(self.decide(stale, headers=self.ADMIN)[0], 409)
        self.assertEqual(self.work.read_state()["power"], "on")

    def test_delayed_reply_policy_tightening_restart_and_role_narrowing(self):
        self.configure(ACCESS="control", CONFIRM="never", MAX_STEPS="2")
        self.anthropic.replies = [message(call("p1", "power", server="x9-lab", action="soft"),
                                          call("p2", "identify_led", server="x9-lab", seconds=5), stop="tool_use"),
                                  message(block("text", text="Done."))]
        entered, release = threading.Event(), threading.Event()
        stream = self.anthropic.stream

        def delayed(**params):
            if not entered.is_set():
                entered.set()
                release.wait(20)
            return stream(**params)

        self.anthropic.beta.messages.stream = delayed
        status, started = self.json_request("POST", "/hub/api/agent/chat",
                                            {"message": "Shut down x9-lab and blink LED"}, self.OPERATOR)
        self.assertEqual(status, 200)
        conversation_id = started["id"]
        self.assertTrue(entered.wait(20))

        # Tightening CONFIRM during inference forces approval before power runs.
        self.service.agents.config.update({"CONFIRM": "control"})
        release.set()
        first = self.wait_for(lambda: self.card(conversation_id))
        self.assertEqual(first["name"], "power")
        self.assertEqual(self.work.read_state()["power"], "on")

        # Simulate a hub restart while awaiting approval: the pending card is dropped and replay returns 409.
        old = self.service.agents
        restarted = hosted.AgentHost(old.hub, old.config, state_dir=self.temp / "agent",
                                     provider_factory=old.provider_factory)
        self.service.agents = restarted
        self.addCleanup(setattr, self.service, "agents", old)
        restored = restarted.get(conversation_id)
        self.assertFalse(restored.busy)
        self.assertIsNone(restored.awaiting)
        self.assertIsNone(restored.pending)
        self.assertIn("restarted", restored.events[-1]["text"])
        stale_body = {"conversation": conversation_id, "proposal": first["id"], "digest": first["digest"],
                      "approve": True}
        status, reply = self.decide(stale_body, headers=self.ADMIN)
        self.assertEqual(status, 409)
        self.assertIn("nothing is waiting", reply["error"])
        self.assertEqual(self.work.read_state()["power"], "on")
        self.assertEqual(restarted.memory.list(), [])

        # Continue the restored chat, then narrow the requester's role while the new card waits.
        self.anthropic.replies = [message(call("r1", "power", server="x9-lab", action="soft"),
                                          call("r2", "identify_led", server="x9-lab", seconds=5), stop="tool_use"),
                                  message(block("text", text="Stopped."))]
        status, _ = self.json_request("POST", "/hub/api/agent/chat",
                                      {"message": "Try again after restart", "conversation": conversation_id},
                                      self.OPERATOR)
        self.assertEqual(status, 200)
        pending = self.wait_for(lambda: self.card(conversation_id))
        job = restored.job
        remaining_turns = job["turns"]
        remaining_calls = job["tool_calls"]
        banked = job["used"]
        self.assertEqual(remaining_turns, 1)

        with mock.patch.dict(FakeConsole.USERS, {"session=op": {"user": "bob", "role": "viewer"}}):
            pending_body = {"conversation": conversation_id, "proposal": pending["id"], "digest": pending["digest"],
                            "approve": True}
            # Note: hub.py only sets fresh=True on /serial and /power, so a demoted operator's cached cookie
            # is not re-checked at POST /hub/api/agent/decide within the 15s TTL (reported separately).
            # Even when an admin approves, _actor_role re-reads the requester's role fresh and stops both calls.
            self.assertEqual(self.decide(pending_body, headers=self.ADMIN)[0], 200)
            self.wait_for(lambda: not restored.busy)

        recent_tools = [event for event in restored.events if event["type"] == "tool"]
        self.assertEqual(len(recent_tools), 2)
        self.assertTrue(all(not event["ok"] and "viewer role" in event["summary"] for event in recent_tools))
        self.assertEqual(job["turns"], remaining_turns - 1)
        self.assertEqual(job["tool_calls"], remaining_calls)
        self.assertGreaterEqual(job["used"], banked)
        self.assertEqual(self.work.read_state()["power"], "on")
        self.assertEqual(restarted.memory.list(), [])
        self.assertEqual(restored.events[-1]["text"], "Stopped.")


if __name__ == "__main__":
    unittest.main()
