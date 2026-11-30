import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.deps import get_current_user
from app.database import get_db
from app.routers import rootcall_portal
from app.services import number_search


def num(phone, city, rate="X"):
    return {"phone_number": phone, "locality": city, "rate_center": rate,
            "region_information": [{"region_name": "FL", "region_type": "state"}]}


class LocateTest(unittest.TestCase):
    def test_zip_becomes_city_state_and_area_codes(self):
        place = number_search.locate("32801")
        self.assertEqual((place["city"], place["state"]), ("Orlando", "FL"))
        self.assertIn("407", place["area_codes"])

    def test_bad_zips_are_rejected(self):
        for bad in ("", "1234", "abcde", "123456", "00000"):
            with self.subTest(zip=bad), self.assertRaises(number_search.UnknownZip):
                number_search.locate(bad)

    def test_distance_is_sensible(self):
        orlando = number_search.locate("32801")
        near = number_search.distance_from(orlando, "Kissimmee", "FL")
        far = number_search.distance_from(orlando, "Miami", "FL")
        self.assertLess(near, 30)
        self.assertGreater(far, 150)
        self.assertIsNone(number_search.distance_from(orlando, "Nowhereville", "FL"))
        self.assertIsNone(number_search.distance_from(orlando, None, "FL"))


class SearchNearZipTest(unittest.TestCase):
    def test_own_area_code_numbers_come_first_and_enough_stops_the_search(self):
        calls = []

        def search(**kw):
            calls.append(kw)
            code = kw.get("area_code")
            return [num(f"+1{code}555{n:04d}", "Orlando") for n in range(15)] if code else []
        result = number_search.search_near_zip(search, "32801")
        self.assertEqual(result["match"], "area_code")
        self.assertEqual(len(result["numbers"]), number_search.TARGET)
        self.assertTrue(all(n["match"] == "area_code" for n in result["numbers"]))
        self.assertFalse(any("administrative_area" in c for c in calls))

    def test_widens_to_city_then_state_sorted_by_distance(self):
        def search(**kw):
            if kw.get("area_code"):
                return []
            if kw.get("locality"):
                return [num("+14075550001", "Orlando")]
            return [num("+13055550001", "Miami"), num("+13525550002", "Kissimmee"), num("+19045550003", "Jacksonville")]
        result = number_search.search_near_zip(search, "32801")
        order = [n["phone_number"] for n in result["numbers"]]
        self.assertEqual(order[0], "+14075550001")  # city match first, then the rest of the state by distance
        state = [n for n in result["numbers"] if n["match"] == "state"]
        miles = [n["distance_miles"] for n in state]
        self.assertEqual(miles, sorted(miles))
        self.assertEqual(state[0]["locality"], "Kissimmee")
        self.assertEqual(result["match"], "city")
        self.assertEqual(result["location"]["state"], "FL")

    def test_numbers_are_not_listed_twice(self):
        def search(**kw):
            return [num("+14075550001", "Orlando")]
        result = number_search.search_near_zip(search, "32801")
        self.assertEqual(len(result["numbers"]), 1)

    def test_nothing_anywhere_returns_an_empty_list(self):
        result = number_search.search_near_zip(lambda **kw: [], "32801")
        self.assertEqual(result["numbers"], [])
        self.assertIsNone(result["match"])


class EndpointTest(unittest.TestCase):
    def setUp(self):
        user = MagicMock(id=7, stripe_customer_id="cus_1", email="a@example.com")
        app = FastAPI()
        app.include_router(rootcall_portal.router)
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_db] = lambda: MagicMock()
        for target in ("require_paid_account", "require_agreements"):
            patcher = patch.object(rootcall_portal, target, lambda *a, **k: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(rootcall_portal, "automated_onboarding_enabled", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = MagicMock()
        patcher = patch.object(rootcall_portal, "TelnyxService", return_value=self.service)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_zip_search(self):
        self.service.search_available_numbers.side_effect = lambda **kw: [num("+14075550001", "Orlando")] if kw.get("area_code") == "407" else []
        body = self.client.get("/api/rootcall/available-numbers?zip=32801").json()
        self.assertTrue(body["success"])
        self.assertEqual(body["numbers"][0]["phone_number"], "+14075550001")
        self.assertEqual(body["location"]["city"], "Orlando")

    def test_bad_zip_and_area_code_are_422(self):
        self.assertEqual(self.client.get("/api/rootcall/available-numbers?zip=12ab5").status_code, 422)
        self.assertEqual(self.client.get("/api/rootcall/available-numbers?zip=00000").status_code, 422)
        self.assertEqual(self.client.get("/api/rootcall/available-numbers?area_code=1234").status_code, 422)
        self.service.search_available_numbers.assert_not_called()

    def test_empty_area_code_falls_back_to_closest_numbers(self):
        def search(**kw):
            return [num("+14075550009", "Orlando")] if kw.get("best_effort") else []
        self.service.search_available_numbers.side_effect = search
        body = self.client.get("/api/rootcall/available-numbers?area_code=689").json()
        self.assertEqual(body["match"], "nearby")
        self.assertEqual(body["count"], 1)

    def test_provider_errors_do_not_leak_details(self):
        self.service.search_available_numbers.side_effect = RuntimeError("secret telnyx body")
        response = self.client.get("/api/rootcall/available-numbers?area_code=407")
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("secret", response.text)


if __name__ == "__main__":
    unittest.main()
