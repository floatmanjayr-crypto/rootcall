"""Customers must accept every agreement before paying or buying a number."""
import os
import re
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")
os.environ.setdefault("TELNYX_API_KEY", "test-unused-key")
os.environ.setdefault("RETELL_API_KEY", "test-unused-key")

import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, get_db
from app.models import User
from app.models.legal_acceptance import LegalAcceptance
from app.routers import auth, legal as legal_router, payments, rootcall_portal
from app.services import legal_documents as legal


class LegalAgreementsTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(settings, "JWT_SECRET_KEY", "test-only-legal-signing-key"))
        self.stack.enter_context(patch.object(settings, "AUTOMATED_ONBOARDING", False))
        self.stack.enter_context(patch.object(settings, "APP_BASE_URL", "https://rootcall.example"))
        self.stack.enter_context(patch.object(stripe, "api_key", "sk_test_fake"))
        self.stack.enter_context(patch.dict(payments.PRICE_MAP, {"essential": "price_e"}))
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.addCleanup(self.db.close)
        app = FastAPI()
        for router in (auth.router, payments.router, legal_router.router, rootcall_portal.router):
            app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.session = self.stack.enter_context(patch.object(stripe.checkout.Session, "create"))
        self.session.return_value = SimpleNamespace(id="cs_1", url="https://checkout.stripe.test/cs_1")
        self.telnyx = Mock()
        self.stack.enter_context(patch.object(rootcall_portal, "TelnyxService", return_value=self.telnyx))
        self.stack.enter_context(patch.object(rootcall_portal, "RetellService", return_value=Mock()))

    def signup(self):
        response = self.client.post("/api/auth/signup", json={
            "full_name": "Jordan Green", "email": "owner@example.com", "password": "valid-password"})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        return data, {"Authorization": f"Bearer {data['access_token']}"}

    def mark_paid(self, data):
        self.db.get(User, data["user"]["id"]).stripe_customer_id = "cus_test"
        self.db.commit()

    def accept_all(self, headers, **extra):
        return self.client.post("/api/legal/accept", headers=headers,
                                json={"accepted": legal.REQUIRED_KEYS, **extra})

    def test_new_accounts_are_sent_to_the_agreements_before_anything_else(self):
        data, _ = self.signup()
        self.assertEqual(data["next_url"], "/static/agreements.html")

    def test_checkout_search_and_purchase_wait_for_the_agreements(self):
        data, headers = self.signup()
        self.db.get(User, data["user"]["id"]).stripe_customer_id = "cus_test"
        self.db.commit()
        checkout = self.client.post("/api/payments/create-checkout", headers=headers, json={"tier": "essential"})
        self.assertEqual(checkout.status_code, 428, checkout.text)
        found = self.client.get("/api/rootcall/available-numbers?area_code=202", headers=headers)
        self.assertEqual(found.status_code, 428, found.text)
        bought = self.client.post("/api/rootcall/provision", headers=headers,
                                  json={"phone_number": "+12025550100", "area_code": "202"})
        self.assertEqual(bought.status_code, 428, bought.text)
        self.session.assert_not_called()
        self.telnyx.search_available_numbers.assert_not_called()
        self.telnyx.order_number.assert_not_called()

    def test_accepting_everything_is_recorded_with_evidence(self):
        data, headers = self.signup()
        self.mark_paid(data)
        done = self.client.post("/api/legal/accept", headers={**headers, "x-forwarded-for": "203.0.113.9, 10.0.0.1",
                                                              "user-agent": "unit-test"},
                                json={"accepted": legal.REQUIRED_KEYS, "marketing": True})
        self.assertEqual(done.status_code, 200, done.text)
        self.assertNotEqual(done.json()["next_url"], "/static/agreements.html")
        rows = self.db.query(LegalAcceptance).filter_by(user_id=data["user"]["id"]).all()
        self.assertEqual({row.document_key for row in rows}, set(legal.REQUIRED_KEYS) | {"marketing"})
        terms = next(row for row in rows if row.document_key == "terms")
        self.assertEqual(terms.version, legal.DOCUMENT_VERSION)
        self.assertEqual(terms.text_sha256, legal.text_hash(legal.document_text("terms")))
        self.assertEqual(terms.ip_address, "203.0.113.9")
        self.assertEqual(terms.user_agent, "unit-test")

    def test_account_agreements_unlock_checkout_and_phone_agreements_come_after_payment(self):
        data, headers = self.signup()
        status = self.client.get("/api/legal/status", headers=headers).json()
        self.assertEqual(status["stage"], "checkout")
        self.assertEqual({doc["key"] for doc in status["documents"]}, set(legal.CHECKOUT_KEYS))
        done = self.accept_all(headers)
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual({row.document_key for row in self.db.query(LegalAcceptance)}, set(legal.CHECKOUT_KEYS))
        checkout = self.client.post("/api/payments/create-checkout", headers=headers, json={"tier": "essential"})
        self.assertEqual(checkout.status_code, 200, checkout.text)
        # After paying, the phone-related agreements are still owed before any number is chosen.
        self.mark_paid(data)
        later = self.client.get("/api/legal/status", headers=headers).json()
        self.assertEqual(later["stage"], "setup")
        self.assertFalse(later["all_accepted"])
        waiting = [doc["key"] for doc in later["documents"] if not doc["accepted"]]
        self.assertEqual(set(waiting), set(legal.REQUIRED_KEYS) - set(legal.CHECKOUT_KEYS))
        found = self.client.get("/api/rootcall/available-numbers?area_code=202", headers=headers)
        self.assertEqual(found.status_code, 428, found.text)
        self.assertEqual(self.client.post("/api/auth/login", data={"username": "owner@example.com",
                         "password": "valid-password"}).json()["next_url"], "/static/agreements.html")
        self.assertEqual(self.accept_all(headers).status_code, 200)
        self.telnyx.search_available_numbers.return_value = []
        found = self.client.get("/api/rootcall/available-numbers?area_code=202", headers=headers)
        self.assertNotEqual(found.status_code, 428, found.text)

    def test_every_required_agreement_must_be_accepted_and_marketing_stays_optional(self):
        data, headers = self.signup()
        self.mark_paid(data)
        partial = self.client.post("/api/legal/accept", headers=headers,
                                   json={"accepted": legal.REQUIRED_KEYS[:-1], "marketing": True})
        self.assertEqual(partial.status_code, 422, partial.text)
        self.assertIn("Emergency Services Disclosure", partial.json()["detail"])
        self.assertEqual(self.db.query(LegalAcceptance).count(), 0)
        self.assertEqual(self.accept_all(headers).status_code, 200)
        keys = {row.document_key for row in self.db.query(LegalAcceptance)}
        self.assertNotIn("marketing", keys)

    def test_accepting_twice_does_not_duplicate_records(self):
        data, headers = self.signup()
        self.mark_paid(data)
        self.accept_all(headers)
        self.accept_all(headers, marketing=True)
        self.assertEqual(self.db.query(LegalAcceptance).count(), len(legal.REQUIRED_KEYS) + 1)

    def test_a_new_document_version_asks_customers_again(self):
        data, headers = self.signup()
        self.mark_paid(data)
        self.accept_all(headers)
        self.assertTrue(self.client.get("/api/legal/status", headers=headers).json()["all_accepted"])
        with patch.object(legal, "DOCUMENT_VERSION", "2027-01-01"):
            status = self.client.get("/api/legal/status", headers=headers).json()
            self.assertFalse(status["all_accepted"])
            self.assertEqual(status["version"], "2027-01-01")

    def test_status_requires_a_signed_in_user_but_documents_are_public(self):
        self.assertEqual(self.client.get("/api/legal/status").status_code, 401)
        listing = self.client.get("/api/legal/documents")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual([doc["key"] for doc in listing.json()["documents"]], legal.REQUIRED_KEYS)
        self.assertEqual(self.client.get("/api/legal/documents/nope").status_code, 404)

    def test_documents_use_the_product_name_and_fill_business_details(self):
        for key in legal.REQUIRED_KEYS:
            text = legal.document_text(key)
            self.assertNotRegex(text, r"RootCall(?!er)", key)
            self.assertNotIn("{{", text, key)
            self.assertIn("Effective Date:", text)
        with patch.dict(os.environ, {"LEGAL_ADDRESS": ""}):
            text = legal.document_text("terms")
            self.assertNotIn("Insert Business Address", text)
            self.assertNotIn("{{", text)
            self.assertNotIn("LEGAL_ADDRESS", legal.unfilled_business_details())
            contact = text[text.index("### 15. Contact"):]
            self.assertEqual(len([line for line in contact.splitlines() if line.strip()]), 5)
        with patch.dict(os.environ, {"LEGAL_ADDRESS": "1 Main St, Miami, FL 33101"}):
            self.assertIn("1 Main St, Miami, FL 33101", legal.document_text("privacy"))
        with patch.dict(os.environ, {"LEGAL_ENTITY_NAME": "Example Holdings LLC",
                                     "LEGAL_EMAIL": "legal@example.com"}):
            text = legal.document_text("terms")
        self.assertIn("Example Holdings LLC", text)
        self.assertIn("legal@example.com", text)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PRIVACY_EMAIL", None)
            self.assertIn("PRIVACY_EMAIL", legal.unfilled_business_details())


if __name__ == "__main__":
    unittest.main()
