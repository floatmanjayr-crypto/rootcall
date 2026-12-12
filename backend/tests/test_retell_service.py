import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


def load_service():
    config = ModuleType("app.config")
    config.settings = SimpleNamespace(RETELL_API_KEY="unused-test-key")
    requests = ModuleType("requests")
    service_path = Path(__file__).resolve().parents[1] / "app/services/retell_service.py"
    spec = importlib.util.spec_from_file_location("retell_service_under_test", service_path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"app.config": config, "requests": requests}):
        spec.loader.exec_module(module)
    return module


class RetellPublishingTest(unittest.TestCase):
    def setUp(self):
        self.module = load_service()
        self.service = self.module.RetellService(api_key="unused-test-key")


    def test_screening_prompt_binds_owner_privately_and_rejects_other_names(self):
        prompt = self.module.build_scam_screening_prompt("Jordan Example")
        self.assertIn("Jordan Example", prompt)
        self.assertIn("Never reveal or suggest the stored owner name", prompt)
        self.assertIn("A name match is not authentication", prompt)
        self.assertIn("recipient-routing rule", prompt)
        self.assertIn("do not transfer", prompt.lower())
        self.assertIn("bank, credit union, card issuer", prompt)


    def test_prompt_accepts_first_or_last_name_as_recipient_variants(self):
        prompt = self.module.build_scam_screening_prompt("Jordan Example")
        self.assertIn("first name alone", prompt)
        self.assertIn("last name alone", prompt)
        self.assertIn("ignoring capitalization", prompt)
        self.assertIn("Your FIRST spoken message must be:", prompt)
        self.assertIn("before asking what the call is about", prompt)
        self.assertIn('If the protected owner is "Jordan Example" and the caller says "Michael"', prompt)
        self.assertIn("do not say \"what would you like to speak to michael about?\"", prompt.lower())

    def test_every_agent_prompt_uses_the_one_handbook_and_greeting(self):
        handbook = self.module.SCREENING_HANDBOOK
        self.assertTrue(handbook.startswith("# ROOTCALL — AI CALL SCREENING AGENT"))
        self.assertIn("RECIPIENT VERIFICATION", handbook)
        prompt = self.module.build_scam_screening_prompt("Jordan Example", handbook)
        self.assertEqual(prompt.count(handbook), 1)
        self.assertEqual(prompt.count(self.module.SCREENING_GREETING), 1 + handbook.count(self.module.SCREENING_GREETING))
        self.assertNotIn("RootCall AI Assistant", prompt)
        self.assertNotIn("Who would you like to speak with", prompt)

    def test_screening_prompt_fails_closed_without_owner_identity(self):
        prompt = self.module.build_scam_screening_prompt(None)
        self.assertIn("OWNER IDENTITY IS NOT CONFIGURED", prompt)
        self.assertIn("do not transfer any caller", prompt)

    def test_screening_prompt_preserves_existing_handbook_without_nesting_on_resync(self):
        handbook = "ROOT CALL — ADVANCED SCAM SHIELD\\nOriginal greeting and screening rules."
        first_sync = self.module.build_scam_screening_prompt("Jordan Example", handbook)
        self.assertIn(handbook, first_sync)
        self.assertIn("who are you calling for?", first_sync)
        second_sync = self.module.build_scam_screening_prompt("Jordan Example", first_sync)
        self.assertEqual(second_sync.count("ROOTCALL ORIGINAL HANDBOOK BEGIN"), 1)
        self.assertEqual(second_sync.count(handbook), 1)

    def test_update_screening_identity_updates_prompt_and_greeting_without_publishing_agent(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-test"}}
        llm = {"general_prompt": "Original master handbook text"}
        with patch.object(self.service, "_get", side_effect=[agent, llm]) as get, patch.object(self.service, "update_llm", return_value={"ok": True}) as update_llm, patch.object(self.service, "publish_agent") as publish:
            result = self.service.update_screening_identity("agent-test", "Jordan Example")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(get.call_args_list[0].args[0], "/get-agent/agent-test")
        self.assertEqual(get.call_args_list[1].args[0], "/get-retell-llm/llm-test")
        self.assertEqual(update_llm.call_args.kwargs["llm_id"], "llm-test")
        self.assertIn("Jordan Example", update_llm.call_args.kwargs["general_prompt"])
        self.assertIn(self.module.SCREENING_HANDBOOK, update_llm.call_args.kwargs["general_prompt"])
        self.assertNotIn("Original master handbook text", update_llm.call_args.kwargs["general_prompt"])
        self.assertEqual(
            update_llm.call_args.kwargs["begin_message"],
            "Hello, you've reached rootcaller ai assistance, who are you calling for?"
        )
        publish.assert_not_called()

    def test_creation_publishes_returned_version(self):
        with patch.object(self.service, "_post", return_value={"agent_id": "agent-test", "version": 0}), patch.object(self.service, "publish_agent") as publish:
            agent_id = self.service.create_agent("Test", "llm-test")
        self.assertEqual(agent_id, "agent-test")
        publish.assert_called_once_with("agent-test", version=0)

    def test_publish_uses_version_endpoint_and_payload(self):
        with patch.object(self.service, "_post", return_value={}) as post:
            self.service.publish_agent("agent-test", version=2)
        post.assert_called_once_with(
            "/publish-agent-version/agent-test", {"version": 2}, expected=(200, 201, 204)
        )

    def test_existing_callers_fetch_current_version(self):
        with patch.object(self.service, "_get", return_value={"version": 3}) as get, patch.object(self.service, "_post", return_value={}) as post:
            self.service.publish_agent("agent-test")
        get.assert_called_once_with("/get-agent/agent-test")
        self.assertEqual(post.call_args.args[1], {"version": 3})

    def test_missing_version_does_not_send_publish_request(self):
        with patch.object(self.service, "_get", return_value={}), patch.object(self.service, "_post") as post:
            with self.assertRaisesRegex(RuntimeError, "No valid agent version"):
                self.service.publish_agent("agent-test")
        post.assert_not_called()

    def test_publish_accepts_empty_success_responses(self):
        for status_code in (200, 201, 204):
            with self.subTest(status_code=status_code):
                response = Mock(status_code=status_code, text="")
                with patch.object(self.module.requests, "post", return_value=response, create=True):
                    result = self.service.publish_agent("agent-test", version=0)
                self.assertEqual(result, {})

    def test_import_uses_weighted_agent_bindings(self):
        with patch.object(self.service, "_post", return_value={}) as post:
            self.service.import_phone_number(
                "+14075550100", "sip.telnyx.com", "sip-user", "sip-password",
                inbound_agent_id="agent-in", outbound_agent_id="agent-out",
            )
        post.assert_called_once_with("/import-phone-number", {
            "phone_number": "+14075550100",
            "termination_uri": "sip.telnyx.com",
            "sip_trunk_auth_username": "sip-user",
            "sip_trunk_auth_password": "sip-password",
            "inbound_agents": [{"agent_id": "agent-in", "weight": 1.0}],
            "outbound_agents": [{"agent_id": "agent-out", "weight": 1.0}],
        }, expected=(200, 201))

    def test_update_uses_weighted_agent_bindings(self):
        with patch.object(self.service, "_patch", return_value={}) as patch_request:
            self.service.update_phone_number(
                "+14075550100", inbound_agent_id="agent-in", outbound_agent_id="agent-out"
            )
        patch_request.assert_called_once_with("/update-phone-number/+14075550100", {
            "inbound_agents": [{"agent_id": "agent-in", "weight": 1.0}],
            "outbound_agents": [{"agent_id": "agent-out", "weight": 1.0}],
        }, expected=200)

    def test_service_authenticates_with_configured_key(self):
        self.assertEqual(self.service.headers["Authorization"], "Bearer unused-test-key")

    def test_transfer_updates_llm_preserves_tools_and_uses_sip_refer_without_republishing(self):
        existing_tools = [{"type": "custom", "name": "lookup_contact"}]
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-test"}}
        with patch.object(self.service, "_get", side_effect=[agent, {"general_tools": existing_tools}]), \
                patch.object(self.service, "_patch", return_value={}) as update, \
                patch.object(self.service, "publish_agent") as publish:
            self.service.configure_transfer_tool("agent-test", "+12025550102")
        update.assert_called_once_with("/update-retell-llm/llm-test", {
            "general_tools": existing_tools + [
                {"type": "end_call", "name": "end_call", "description": "End calls that are identified as spam, scams, or unsafe."},
                {
                    "type": "transfer_call", "name": "transfer_call",
                    "description": "Transfer a screened legitimate caller to this RootCaller customer's personal phone.",
                    "transfer_destination": {"type": "predefined", "number": "+12025550102"},
                    "transfer_option": {"type": "cold_transfer", "cold_transfer_mode": "sip_refer"},
                },
            ],
        }, expected=200)
        publish.assert_not_called()

    def test_saving_the_same_number_again_repairs_an_agent_set_up_with_sip_invite(self):
        def tool(mode):
            return {"type": "transfer_call", "name": "transfer_call",
                    "transfer_destination": {"type": "predefined", "number": "+12025550102"},
                    "transfer_option": {"type": "cold_transfer", "cold_transfer_mode": mode}}
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-test"}}
        for mode, rewritten in (("sip_invite", True), (None, True), ("sip_refer", False)):
            with self.subTest(mode=mode):
                llm = {"general_tools": [tool(mode) if mode else {**tool("x"), "transfer_option": {"type": "cold_transfer"}}]}
                with patch.object(self.service, "_get", side_effect=[agent, llm]), \
                        patch.object(self.service, "configure_transfer_tool") as configure:
                    result = self.service.set_forwarding_number("agent-test", "+12025550102")
                self.assertEqual(result, rewritten)
                self.assertEqual(configure.called, rewritten)

    def test_published_llm_is_edited_on_a_new_agent_draft(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-old", "version": 3},
                 "version": 3, "is_published": True}
        llm = {"general_tools": [], "version": 3}
        draft_agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-old", "version": 4}, "version": 4}
        patches = []

        def fake_patch(path, payload, expected=None):
            patches.append((path, payload))
            if len(patches) == 1:
                raise RuntimeError("Cannot update published LLM")
            return {"ok": True}

        with patch.object(self.service, "_get", side_effect=[agent, llm, draft_agent]) as get, \
                patch.object(self.service, "_patch", side_effect=fake_patch), \
                patch.object(self.service, "_post", return_value={"version": 4}) as post, \
                patch.object(self.service, "publish_agent") as publish:
            self.service.configure_transfer_tool("agent-test", "+12025550102")
        post.assert_called_once_with("/create-agent-version/agent-test", {"base_version": 3}, expected=(200, 201))
        get.assert_called_with("/get-agent/agent-test?version=4")
        self.assertEqual(patches[1][0], "/update-retell-llm/llm-old?version=4")
        self.assertTrue(any(t.get("name") == "transfer_call" for t in patches[1][1]["general_tools"]))
        publish.assert_called_once_with("agent-test", version=4)

    def test_forwarding_tool_reads_the_per_call_number_with_sip_refer(self):
        tool = self.module.RetellService.forwarding_transfer_tool()
        self.assertEqual(tool["transfer_destination"], {"type": "predefined", "number": "{{rootcall_forwarding}}"})
        self.assertEqual(tool["transfer_option"]["cold_transfer_mode"], "sip_refer")
        self.assertTrue(any(t["type"] == "end_call" for t in self.module.RetellService.default_general_tools()))

    def test_ensure_forwarding_tool_does_not_touch_an_llm_that_already_has_it(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-1"}}
        llm = {"general_tools": [self.module.RetellService.forwarding_transfer_tool()]}
        with patch.object(self.service, "_get", side_effect=[agent, llm]), \
                patch.object(self.service, "_patch") as patched, patch.object(self.service, "_post") as posted:
            self.assertFalse(self.service.ensure_forwarding_tool("agent-1"))
        patched.assert_not_called()
        posted.assert_not_called()

    def test_ensure_forwarding_tool_replaces_a_fixed_number_and_keeps_other_tools(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-1"}}
        old = {"type": "transfer_call", "name": "transfer_call",
               "transfer_destination": {"type": "predefined", "number": "+12025550100"}}
        llm = {"general_tools": [{"type": "end_call", "name": "end_call"}, {"type": "custom", "name": "lookup"}, old]}
        with patch.object(self.service, "_get", side_effect=[agent, llm]), \
                patch.object(self.service, "_patch", return_value={}) as patched:
            self.assertTrue(self.service.ensure_forwarding_tool("agent-1"))
        sent = patched.call_args.args[1]["general_tools"]
        self.assertEqual([t["name"] for t in sent], ["end_call", "lookup", "transfer_call"])
        self.assertEqual(sent[-1]["transfer_destination"]["number"], "{{rootcall_forwarding}}")

    def test_set_forwarding_number_skips_the_edit_when_the_agent_already_has_it(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-1"}}
        tool = {"type": "transfer_call", "name": "transfer_call",
                "transfer_destination": {"type": "predefined", "number": "+12025550102"},
                "transfer_option": {"type": "cold_transfer", "cold_transfer_mode": "sip_refer"}}
        with patch.object(self.service, "_get", side_effect=[agent, {"general_tools": [tool]}]), \
                patch.object(self.service, "configure_transfer_tool") as configure:
            self.assertFalse(self.service.set_forwarding_number("agent-1", "+12025550102"))
        configure.assert_not_called()

    def test_set_forwarding_number_replaces_the_placeholder_with_the_real_number(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-1"}}
        tool = self.module.RetellService.forwarding_transfer_tool()
        with patch.object(self.service, "_get", side_effect=[agent, {"general_tools": [tool]}]), \
                patch.object(self.service, "configure_transfer_tool") as configure:
            self.assertTrue(self.service.set_forwarding_number("agent-1", "+12025550102"))
        configure.assert_called_once_with("agent-1", "+12025550102", custom_sip_headers=None)

    def test_ensure_inbound_webhook_only_changes_a_different_url(self):
        url = "https://app.example/retell/rootcall-inbound"
        with patch.object(self.service, "get_phone_number", return_value={"inbound_webhook_url": url}), \
                patch.object(self.service, "update_phone_number") as update:
            self.assertFalse(self.service.ensure_inbound_webhook("+12025550100", url))
        update.assert_not_called()
        with patch.object(self.service, "get_phone_number", return_value={}), \
                patch.object(self.service, "update_phone_number") as update:
            self.assertTrue(self.service.ensure_inbound_webhook("+12025550100", url))
        update.assert_called_once_with("+12025550100", inbound_webhook_url=url)

    def test_identity_sync_on_a_published_llm_uses_a_new_agent_draft(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-old", "version": 3},
                 "version": 3, "is_published": True}
        draft_agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-old", "version": 4}, "version": 4}
        with patch.object(self.service, "_get", side_effect=[agent, {"general_prompt": ""}, draft_agent]), \
                patch.object(self.service, "update_llm", side_effect=RuntimeError("Cannot update published LLM")), \
                patch.object(self.service, "_post", return_value={"version": 4}), \
                patch.object(self.service, "_patch", return_value={}) as patched, \
                patch.object(self.service, "publish_agent") as publish:
            self.service.update_screening_identity("agent-test", "Jordan Example")
        path, body = patched.call_args.args[0], patched.call_args.args[1]
        self.assertEqual(path, "/update-retell-llm/llm-old?version=4")
        self.assertIn("Jordan Example", body["general_prompt"])
        self.assertIn("begin_message", body)
        publish.assert_called_once_with("agent-test", version=4)

    def test_other_llm_update_errors_are_not_swallowed(self):
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-old"}}
        with patch.object(self.service, "_get", side_effect=[agent, {"general_tools": []}]), \
                patch.object(self.service, "_patch", side_effect=RuntimeError("rate limited")), \
                patch.object(self.service, "_post") as post:
            with self.assertRaises(RuntimeError):
                self.service.configure_transfer_tool("agent-test", "+12025550102")
        post.assert_not_called()

    def test_removing_transfer_preserves_other_tools(self):
        tools = [
            {"type": "end_call", "name": "end_call"},
            {"type": "transfer_call", "name": "transfer_call"},
            {"type": "custom", "name": "lookup_contact"},
        ]
        agent = {"response_engine": {"type": "retell-llm", "llm_id": "llm-test"}}
        with patch.object(self.service, "_get", side_effect=[agent, {"general_tools": tools}]), \
                patch.object(self.service, "_patch", return_value={}) as update, \
                patch.object(self.service, "publish_agent"):
            self.service.configure_transfer_tool("agent-test", None)
        self.assertEqual(update.call_args.args[1]["general_tools"], [tools[0], tools[2]])

    def test_invalid_forwarding_number_does_not_contact_provider(self):
        with patch.object(self.service, "_get") as get:
            with self.assertRaises(ValueError):
                self.service.configure_transfer_tool("agent-test", "invalid")
        get.assert_not_called()

    def test_voice_change_creates_and_publishes_only_the_returned_draft(self):
        with patch.object(self.service, "list_voices", return_value=[{"voice_id": "voice-test"}]), \
                patch.object(self.service, "_get", side_effect=[
                    {"version": 3, "is_published": True}, {"version": 4},
                ]), patch.object(self.service, "_post", return_value={"version": 4}) as post, \
                patch.object(self.service, "_patch", return_value={"voice_id": "voice-test"}) as update, \
                patch.object(self.service, "publish_agent") as publish:
            self.service.update_voice("agent-test", "voice-test")
        post.assert_called_once_with("/create-agent-version/agent-test", {"base_version": 3}, expected=(200, 201))
        update.assert_called_once_with("/update-agent/agent-test", {"version": 4, "voice_id": "voice-test"}, expected=200)
        publish.assert_called_once_with("agent-test", version=4)

    def test_voice_change_does_not_publish_a_different_draft(self):
        with patch.object(self.service, "list_voices", return_value=[{"voice_id": "voice-test"}]), \
                patch.object(self.service, "_get", side_effect=[
                    {"version": 3, "is_published": True}, {"version": 5},
                ]), patch.object(self.service, "_post", return_value={"version": 4}), \
                patch.object(self.service, "_patch", return_value={}), \
                patch.object(self.service, "publish_agent") as publish:
            with self.assertRaisesRegex(RuntimeError, "refusing to publish"):
                self.service.update_voice("agent-test", "voice-test")
        publish.assert_not_called()

    def test_voice_catalog_accepts_list_and_wrapped_provider_responses(self):
        voices = [{"voice_id": "voice-test"}]
        for response in (voices, {"voices": voices}):
            with self.subTest(response=response), patch.object(self.service, "_get", return_value=response):
                self.assertEqual(self.service.list_voices(), voices)


class RetellAgentListTest(unittest.TestCase):
    def setUp(self):
        self.module = load_service()
        self.service = self.module.RetellService(api_key="unused-test-key")

    def test_list_uses_the_v2_post_endpoint_filters_to_voice_and_follows_pages(self):
        pages = [
            {"items": [{"agent_id": "a1"}, {"agent_id": "a2"}], "has_more": True, "pagination_key": "next-1"},
            {"items": [{"agent_id": "a3"}], "has_more": False},
        ]
        with patch.object(self.service, "_post", side_effect=pages) as post:
            agents = self.service.list_agents()
        self.assertEqual([a["agent_id"] for a in agents], ["a1", "a2", "a3"])
        first, second = post.call_args_list
        self.assertEqual(first.args[0], "/v2/list-agents?limit=1000")
        self.assertEqual(first.args[1], {"filter_criteria": {"channel": {"op": "eq", "value": "voice"}}})
        self.assertEqual(second.args[0], "/v2/list-agents?limit=1000&pagination_key=next-1")
        self.assertEqual(first.kwargs, {"expected": 200})

    def test_list_stops_when_retell_claims_more_but_gives_no_key(self):
        with patch.object(self.service, "_post", return_value={"items": [{"agent_id": "a1"}], "has_more": True}) as post:
            self.assertEqual(self.service.list_agents(), [{"agent_id": "a1"}])
        post.assert_called_once()

    def test_list_handles_an_empty_workspace_and_a_page_cap(self):
        with patch.object(self.service, "_post", return_value={"items": [], "has_more": False}):
            self.assertEqual(self.service.list_agents(), [])
        endless = {"items": [{"agent_id": "x"}], "has_more": True, "pagination_key": "k"}
        with patch.object(self.service, "_post", return_value=endless) as post:
            self.assertEqual(len(self.service.list_agents(max_pages=3)), 3)
        self.assertEqual(post.call_count, 3)

    def test_chat_agents_can_still_be_listed(self):
        with patch.object(self.service, "_post", return_value={"items": [], "has_more": False}) as post:
            self.service.list_agents(channel="chat")
        self.assertEqual(post.call_args.args[1]["filter_criteria"]["channel"]["value"], "chat")


if __name__ == "__main__":
    unittest.main()
