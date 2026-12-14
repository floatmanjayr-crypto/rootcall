import json
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from retell.lib.webhook_auth import symmetric
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import Call, PhoneNumber, User
from app.models.rootcall_config import RootCallConfig
from app.routers import retell, rootcall_portal
from app.services import call_alerts
from app.services.retell_service import build_scam_screening_prompt


class PromptAndMessageTest(unittest.TestCase):
    def test_message_only_prompt_forbids_transfers(self):
        prompt = build_scam_screening_prompt("Jordan Example", None, can_transfer=False)
        self.assertIn("MESSAGE-ONLY MODE", prompt)
        self.assertIn("Never offer to connect", prompt)
        self.assertNotIn("MESSAGE-ONLY MODE", build_scam_screening_prompt("Jordan Example"))

    def test_risk_hints(self):
        self.assertEqual(call_alerts.risk_hint("Caller asked for gift cards."), call_alerts.SCAM)
        self.assertEqual(call_alerts.risk_hint("Caller claimed to be from the bank."), call_alerts.SCAM)
        self.assertEqual(call_alerts.risk_hint(""), call_alerts.UNCLEAR)
        self.assertEqual(call_alerts.risk_hint("Caller refused to give a reason."), call_alerts.UNCLEAR)
        self.assertEqual(call_alerts.risk_hint("Dental office confirming a cleaning on Tuesday."), call_alerts.ROUTINE)

    def test_hidden_text_names_nobody(self):
        msg = call_alerts.build_message("+14075550123", "Dentist calling", call_alerts.ROUTINE,
                                        "https://www.rootcaller.com", hide_details=True)
        self.assertNotIn("4075550123", msg["sms"])
        self.assertNotIn("Dentist", msg["sms"])
        self.assertIn("client-portal.html", msg["sms"])

    def test_detailed_text_and_email_escape_input(self):
        msg = call_alerts.build_message("+14075550123", "<script>alert(1)</script> Dentist", call_alerts.ROUTINE,
                                        "https://www.rootcaller.com", hide_details=False)
        self.assertIn("+14075550123", msg["sms"])
        self.assertNotIn("<script>", msg["html"])
        self.assertIn('href="tel:+14075550123"', msg["html"])
        self.assertEqual(msg["subject"], "RootCaller screened a call")


class AlertFlowTest(unittest.TestCase):
    def setUp(self):
        sender = patch.dict(os.environ, {"ALERT_SMS_FROM": "+12025550100"})
        sender.start()
        self.addCleanup(sender.stop)
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.add_all([
            User(id=1, email="owner@example.com", hashed_password="unused", full_name="Owner Person"),
            PhoneNumber(id=1, user_id=1, phone_number="+12025550100"),
        ])
        self.config = RootCallConfig(
            user_id=1, phone_number_id=1, client_name="Owner Person", client_cell="+12025550102",
            retell_agent_id="screen-agent", retell_did="+12025550100", trusted_agent_id="trusted-agent",
            sms_alerts_enabled=True, alert_on_spam=True)
        self.db.add(self.config)
        self.db.commit()
        app = FastAPI()
        app.include_router(retell.router)
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.db.close()
        self.engine.dispose()

    def analyzed(self, summary="Dental office confirming a cleaning.", agent="screen-agent", **extra):
        body = json.dumps({"event": "call_analyzed", "call": {
            "call_id": "c1", "from_number": "+14075550123", "to_number": "+12025550100",
            "direction": "inbound", "agent_id": agent, "call_status": "ended",
            "call_analysis": {"call_summary": summary}, **extra}})
        with patch.object(retell.settings, "RETELL_API_KEY", "k"), \
             patch.object(call_alerts, "deliver") as deliver:
            r = self.client.post("/retell/webhook", content=body, headers={
                "x-retell-signature": symmetric["sign"](body, "k"), "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 200, r.text)
        return deliver

    def test_screened_call_alerts_once(self):
        first = self.analyzed()
        first.assert_called_once()
        plan = first.call_args[0][0]
        self.assertEqual(plan["sms_to"], "+12025550102")
        self.assertEqual(plan["email_to"], "owner@example.com")
        self.assertEqual(plan["sms_from"], "+12025550100")
        self.assertTrue(plan["hide_details"])
        self.assertEqual(plan["risk"], call_alerts.ROUTINE)
        self.analyzed().assert_not_called()  # a repeated webhook does not repeat the alert

    def test_no_text_is_sent_without_a_registered_sender(self):
        with patch.dict(os.environ, {"ALERT_SMS_FROM": ""}):
            plan = self.analyzed().call_args[0][0]
        self.assertIsNone(plan["sms_to"])  # never falls back to an unregistered Shield number
        self.assertEqual(plan["email_to"], "owner@example.com")

    def test_texts_tell_the_customer_how_to_stop(self):
        for hide in (True, False):
            msg = call_alerts.build_message("+12025550123", "Asked about a refund", call_alerts.ROUTINE,
                                            "https://www.rootcaller.com", hide)
            self.assertIn("Reply STOP", msg["sms"])

    def test_connected_and_trusted_calls_are_not_announced(self):
        self.analyzed(disconnection_reason="call_transfer").assert_not_called()

    def test_trusted_agent_calls_are_not_announced(self):
        self.analyzed(agent="trusted-agent").assert_not_called()

    def test_preferences_are_respected(self):
        self.config.sms_alerts_enabled = False
        self.config.email_alerts_enabled = False
        self.db.commit()
        plan = self.analyzed().call_args[0][0]
        self.assertIsNone(plan["sms_to"])
        self.assertIsNone(plan["email_to"])

    def test_scam_hint_respects_spam_alert_setting(self):
        self.config.alert_on_spam = False
        self.db.commit()
        self.analyzed("Caller demanded gift cards.").assert_not_called()

    def test_deliver_sends_text_and_email(self):
        plan = {"from_number": "+14075550123", "summary": "Dentist", "risk": "routine",
                "app_url": "https://www.rootcaller.com", "hide_details": True,
                "sms_to": "+12025550102", "sms_from": "+12025550100", "email_to": "owner@example.com"}
        with patch.object(call_alerts, "send_sms", return_value=True) as sms, \
             patch.object(call_alerts, "email_configured", return_value=True), \
             patch.object(call_alerts.EmailService, "send_email") as email:
            call_alerts.deliver(plan)
        sms.assert_called_once()
        email.assert_called_once()
        self.assertEqual(email.call_args[0][0], "owner@example.com")

    def test_failed_text_does_not_block_email(self):
        plan = {"from_number": "", "summary": "", "risk": "unclear", "app_url": "", "hide_details": True,
                "sms_to": "+12025550102", "sms_from": "+12025550100", "email_to": "owner@example.com"}
        with patch.object(call_alerts, "send_sms", return_value=False), \
             patch.object(call_alerts, "email_configured", return_value=True), \
             patch.object(call_alerts.EmailService, "send_email") as email:
            call_alerts.deliver(plan)
        email.assert_called_once()


class ModeSwitchTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.add_all([
            User(id=1, email="owner@example.com", hashed_password="unused", full_name="Owner Person"),
            PhoneNumber(id=1, user_id=1, phone_number="+12025550100", telnyx_connection_id="conn"),
        ])
        self.config = RootCallConfig(
            user_id=1, phone_number_id=1, client_name="Owner Person", client_cell="+12025550102",
            retell_agent_id="screen-agent", retell_did="+12025550100")
        self.db.add(self.config)
        self.db.commit()
        app = FastAPI()
        app.include_router(rootcall_portal.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[rootcall_portal.get_current_user] = lambda: self.db.get(User, 1)
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.db.close()
        self.engine.dispose()

    def patch_retell(self):
        retell_cls = patch.object(rootcall_portal, "RetellService")
        mock = retell_cls.start()
        self.addCleanup(retell_cls.stop)
        return mock.return_value

    def test_new_config_defaults_to_notify_with_privacy_on(self):
        data = self.client.get("/api/rootcall/config/1").json()
        self.assertEqual(data["call_handling_mode"], "screen_and_notify")
        self.assertTrue(data["email_alerts_enabled"])
        self.assertTrue(data["sms_hide_details"])

    def enable_addon(self):
        self.config.live_transfer_enabled = True
        self.db.commit()

    def test_transfer_requires_the_paid_add_on(self):
        self.patch_retell()
        r = self.client.patch("/api/rootcall/config/1", json={
            "call_handling_mode": "screen_and_transfer", "transfer_number": "+12025550188"})
        self.assertEqual(r.status_code, 402)
        self.assertIn("paid add-on", r.json()["detail"])
        self.db.expire_all()
        self.assertEqual(self.config.call_handling_mode, "screen_and_notify")

    def test_transfer_requires_a_secondary_number(self):
        self.patch_retell()
        self.enable_addon()
        r = self.client.patch("/api/rootcall/config/1", json={"call_handling_mode": "screen_and_transfer"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("secondary", r.json()["detail"])

    def test_secondary_number_cannot_be_own_phone_or_shield_number(self):
        self.patch_retell()
        self.enable_addon()
        for number in ("+12025550102", "+12025550100"):
            r = self.client.patch("/api/rootcall/config/1", json={
                "call_handling_mode": "screen_and_transfer", "transfer_number": number})
            self.assertEqual(r.status_code, 422, number)

    def test_phone_number_cannot_equal_the_secondary_number(self):
        self.patch_retell()
        self.config.transfer_number = "+12025550188"
        self.db.commit()
        r = self.client.patch("/api/rootcall/config/1", json={"client_cell": "+12025550188"})
        self.assertEqual(r.status_code, 422)

    def test_transfer_with_add_on_sends_calls_to_the_secondary_number_only(self):
        retell_service = self.patch_retell()
        telnyx = patch.object(rootcall_portal, "TelnyxService").start()
        self.addCleanup(patch.stopall)
        telnyx.return_value.trunk_username.return_value = "sip-user"
        self.enable_addon()
        r = self.client.patch("/api/rootcall/config/1", json={
            "call_handling_mode": "screen_and_transfer", "transfer_number": "(202) 555-0188"})
        self.assertEqual(r.status_code, 200, r.text)
        retell_service.set_forwarding_number.assert_called_with(
            "screen-agent", "+12025550188", custom_sip_headers={"X-Telnyx-Username": "sip-user"})
        self.assertTrue(retell_service.update_screening_identity.call_args.kwargs["can_transfer"])
        self.db.expire_all()
        self.assertEqual(self.config.call_handling_mode, "screen_and_transfer")
        self.assertEqual(self.config.transfer_number, "+12025550188")
        self.assertEqual(self.config.client_cell, "+12025550102")  # trusted contacts still go here
        data = self.client.get("/api/rootcall/config/1").json()
        self.assertEqual(data["transfer_number"], "+12025550188")
        self.assertTrue(data["live_transfer_available"])

    def test_billing_exempt_accounts_can_use_transfer(self):
        retell_service = self.patch_retell()
        telnyx = patch.object(rootcall_portal, "TelnyxService").start()
        self.addCleanup(patch.stopall)
        telnyx.return_value.trunk_username.return_value = "sip-user"
        with patch.dict(os.environ, {"BILLING_EXEMPT_EMAILS": "owner@example.com"}):
            r = self.client.patch("/api/rootcall/config/1", json={
                "call_handling_mode": "screen_and_transfer", "transfer_number": "+12025550188"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_switching_back_to_notify_removes_transfer(self):
        self.config.call_handling_mode = "screen_and_transfer"
        self.config.transfer_number = "+12025550188"
        self.db.commit()
        retell_service = self.patch_retell()
        r = self.client.patch("/api/rootcall/config/1", json={"call_handling_mode": "screen_and_notify"})
        self.assertEqual(r.status_code, 200, r.text)
        retell_service.set_forwarding_number.assert_called_with("screen-agent", None)
        self.assertFalse(retell_service.update_screening_identity.call_args.kwargs["can_transfer"])

    def test_retell_failure_keeps_old_mode(self):
        retell_service = self.patch_retell()
        retell_service.set_forwarding_number.side_effect = RuntimeError("Retell down")
        self.config.call_handling_mode = "screen_and_transfer"
        self.db.commit()
        r = self.client.patch("/api/rootcall/config/1", json={"call_handling_mode": "screen_and_notify"})
        self.assertEqual(r.status_code, 502)
        self.db.expire_all()
        self.assertEqual(self.config.call_handling_mode, "screen_and_transfer")

    def test_saving_phone_number_in_notify_mode_does_not_add_transfer(self):
        retell_service = self.patch_retell()
        patch.object(rootcall_portal, "TelnyxService").start()
        self.addCleanup(patch.stopall)
        r = self.client.patch("/api/rootcall/config/1", json={"client_cell": "+12025550177"})
        self.assertEqual(r.status_code, 200, r.text)
        retell_service.set_forwarding_number.assert_not_called()

    def test_invalid_mode_rejected_and_preferences_saved(self):
        self.assertEqual(self.client.patch("/api/rootcall/config/1", json={"call_handling_mode": "bogus"}).status_code, 422)
        r = self.client.patch("/api/rootcall/config/1", json={"sms_hide_details": False, "email_alerts_enabled": False})
        self.assertEqual(r.status_code, 200, r.text)
        data = self.client.get("/api/rootcall/config/1").json()
        self.assertFalse(data["sms_hide_details"])
        self.assertFalse(data["email_alerts_enabled"])


if __name__ == "__main__":
    unittest.main()
