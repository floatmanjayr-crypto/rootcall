import os
import unittest

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import PhoneNumber, User
from app.models.rootcall_config import RootCallConfig, TrustedContact
from app.routers import rootcall_portal
from app.services.contact_import import parse_contacts

VCF = """BEGIN:VCARD
VERSION:3.0
FN:Mom
TEL;TYPE=CELL:(407) 555-0101
TEL;TYPE=HOME:+1 407-555-0102
END:VCARD
BEGIN:VCARD
VERSION:3.0
N:Smith;Dr. Ann;;;
TEL;TYPE=CELL:407 555 0103
END:VCARD
BEGIN:VCARD
VERSION:3.0
FN:No Phone
END:VCARD
"""

GOOGLE_CSV = """First Name,Last Name,Phone 1 - Label,Phone 1 - Value,Phone 2 - Value
Ann,Lee,Mobile,407-555-0104,
Bob,Ray,Home,(407) 555-0105 ::: 407-555-0106,
"""


class ParserTest(unittest.TestCase):
    def test_vcard_with_several_numbers_and_name_fallback(self):
        pairs = parse_contacts(VCF)
        self.assertEqual(pairs, [
            ("Mom", "(407) 555-0101"), ("Mom", "+1 407-555-0102"), ("Dr. Ann Smith", "407 555 0103")])

    def test_google_csv_uses_header_columns(self):
        pairs = parse_contacts(GOOGLE_CSV)
        self.assertIn(("Ann Lee", "407-555-0104"), pairs)
        self.assertIn(("Bob Ray", "(407) 555-0105"), pairs)
        self.assertIn(("Bob Ray", "407-555-0106"), pairs)
        self.assertNotIn(("Ann Lee", "Mobile"), pairs)

    def test_plain_lines_and_headerless_csv(self):
        pairs = parse_contacts("Mom 407 555 0101\nDad, (407) 555-0102\n+14075550103\n\nnot a contact")
        self.assertEqual([p for _, p in pairs], ["407 555 0101", "(407) 555-0102", "+14075550103"])
        self.assertEqual(pairs[0][0], "Mom")
        self.assertEqual(pairs[1][0], "Dad")

    def test_empty_input(self):
        self.assertEqual(parse_contacts(""), [])
        self.assertEqual(parse_contacts(None), [])


class BulkEndpointTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.add(User(id=1, email="owner@example.com", hashed_password="unused"))
        self.db.add(PhoneNumber(id=1, user_id=1, phone_number="+12025550100", telnyx_connection_id="c"))
        self.config = RootCallConfig(
            phone_number_id=1, user_id=1, client_name="Test", client_cell="+12025550102",
            retell_agent_id="agent", retell_did="+12025550100",
            trusted_contacts=["+14075550101"], sms_alerts_enabled=False)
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

    def post(self, body, client_id=1):
        return self.client.post(f"/api/rootcall/trusted-contacts/{client_id}/bulk", json=body)

    def test_imports_vcard_skips_bad_own_and_duplicate_numbers(self):
        text = VCF + "\nBEGIN:VCARD\nFN:Me\nTEL:202-555-0100\nEND:VCARD\nBEGIN:VCARD\nFN:Cell\nTEL:202-555-0102\nEND:VCARD\nBEGIN:VCARD\nFN:Bad\nTEL:12345\nEND:VCARD"
        r = self.post({"text": text})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["added"], 2)          # 0102, 0103 are new
        self.assertEqual(body["already_saved"], 1)  # 0101 was saved before
        self.assertEqual(body["invalid"], 1)
        self.assertEqual(body["own_numbers"], 2)
        self.db.expire_all()
        self.assertEqual(sorted(self.config.trusted_contacts),
                         ["+14075550101", "+14075550102", "+14075550103"])
        names = {t.phone_number: t.name for t in self.db.query(TrustedContact)}
        self.assertEqual(names["+14075550101"], "Mom")

    def test_importing_twice_does_not_duplicate(self):
        self.post({"text": VCF})
        again = self.post({"text": VCF}).json()
        self.assertEqual(again["added"], 0)
        self.assertEqual(self.db.query(TrustedContact).count(), 3)

    def test_picker_contacts_list(self):
        r = self.post({"contacts": [{"name": "Sis", "phone_number": "407-555-0111"}]})
        self.assertEqual(r.json()["added"], 1)

    def test_nothing_found_is_a_clear_error(self):
        r = self.post({"text": "hello there"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("phone numbers", r.json()["detail"])

    def test_limit_is_enforced(self):
        limit = rootcall_portal.TRUSTED_CONTACT_LIMIT
        lines = "\n".join(f"C{i} +1407555{i:04d}" for i in range(limit + 20))
        body = self.post({"text": lines}).json()
        self.assertEqual(body["total"], limit)
        self.assertEqual(body["over_limit"], 20)

    def test_cannot_import_into_someone_elses_account(self):
        self.assertEqual(self.post({"text": VCF}, client_id=2).status_code, 403)
