import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("TELNYX_API_KEY", "test-unused-key")
os.environ.setdefault("RETELL_API_KEY", "test-unused-key")
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import HTTPException

from app.routers import client_onboarding


class EditAgentPromptTest(unittest.TestCase):
    def call(self, retell):
        request = client_onboarding.EditAgentPromptRequest(agent_id="agent-1", general_prompt="Hello")
        with patch.object(client_onboarding, "RetellService", return_value=retell):
            return client_onboarding.edit_agent_prompt(request)

    def test_reads_the_one_agent_instead_of_listing_every_agent(self):
        retell = Mock()
        retell.get_agent.return_value = {"agent_id": "agent-1", "response_engine": {"llm_id": "llm-9"}}
        retell.update_llm.return_value = {"llm_id": "llm-9"}
        result = self.call(retell)
        self.assertEqual(result["llm_id"], "llm-9")
        retell.get_agent.assert_called_once_with("agent-1")
        retell.list_agents.assert_not_called()
        self.assertEqual(retell.update_llm.call_args.kwargs["llm_id"], "llm-9")

    def test_unknown_agent_is_a_404_and_other_retell_failures_are_a_502(self):
        retell = Mock()
        retell.get_agent.side_effect = RuntimeError('{"status":"error","message":"Agent not found"}')
        with self.assertRaises(HTTPException) as caught:
            self.call(retell)
        self.assertEqual(caught.exception.status_code, 404)
        retell.get_agent.side_effect = RuntimeError("upstream timeout")
        with self.assertRaises(HTTPException) as caught:
            self.call(retell)
        self.assertEqual(caught.exception.status_code, 502)

    def test_agents_without_an_llm_are_rejected(self):
        retell = Mock()
        retell.get_agent.return_value = {"agent_id": "agent-1", "response_engine": {}}
        with self.assertRaises(HTTPException) as caught:
            self.call(retell)
        self.assertEqual(caught.exception.status_code, 400)
        retell.update_llm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
