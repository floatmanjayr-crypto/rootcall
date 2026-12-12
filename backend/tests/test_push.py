import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import PushSubscription, User
from app.routers import push as push_router
from app.core.deps import get_current_active_user
from app.services import call_alerts, push

GOOD = "https://fcm.googleapis.com/fcm/send/abc123"


class EndpointRulesTest(unittest.TestCase):
    def test_only_real_push_services_are_accepted(self):
        for endpoint in (GOOD, "https://updates.push.services.mozilla.com/wpush/v2/x",
                         "https://web.push.apple.com/QXYZ", "https://wns2-par02p.notify.windows.com/?token=1"):
            self.assertTrue(push.allowed_endpoint(endpoint), endpoint)
        for endpoint in ("http://fcm.googleapis.com/x", "https://localhost/x", "https://169.254.169.254/latest",
                         "https://evil.example/fcm.googleapis.com", "https://fcm.googleapis.com.evil.example/x",
                         "https://fcm.googleapis.com:8443/x", "", "not a url"):
            self.assertFalse(push.allowed_endpoint(endpoint), endpoint)

    def test_generated_keys_load_for_sending(self):
        import subprocess, sys
        out = subprocess.run([sys.executable, "scripts/generate_vapid_keys.py"], capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.dirname(__file__)), check=True).stdout
        keys = dict(line.split("=", 1) for line in out.strip().splitlines())
        from py_vapid import Vapid
        vapid = Vapid.from_string(keys["VAPID_PRIVATE_KEY"])
        self.assertTrue(vapid.public_key)
        self.assertEqual(len(keys["VAPID_PUBLIC_KEY"]), 87)  # 65-byte uncompressed point, base64url


class PushApiTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.add_all([User(id=1, email="a@example.com", hashed_password="x"),
                         User(id=2, email="b@example.com", hashed_password="x")])
        self.db.commit()
        self.user_id = 1
        app = FastAPI()
        app.include_router(push_router.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_current_active_user] = lambda: self.db.get(User, self.user_id)
        self.client = TestClient(app)
        for name, value in (("VAPID_PUBLIC_KEY", "pubkey"), ("VAPID_PRIVATE_KEY", "privkey")):
            p = patch.object(push_router.settings, name, value)
            p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        self.client.close(); self.db.close(); self.engine.dispose()

    def body(self, endpoint=GOOD):
        return {"endpoint": endpoint, "keys": {"p256dh": "p256dh-key-value", "auth": "authsecret"}}

    def test_config_reports_availability(self):
        data = self.client.get("/api/push/config").json()
        self.assertEqual(data, {"enabled": True, "public_key": "pubkey", "devices": 0})
        with patch.object(push_router.settings, "VAPID_PRIVATE_KEY", ""):
            self.assertEqual(self.client.get("/api/push/config").json()["enabled"], False)

    def test_subscribe_is_saved_once_and_moves_between_accounts(self):
        self.assertEqual(self.client.post("/api/push/subscribe", json=self.body()).status_code, 200)
        self.client.post("/api/push/subscribe", json=self.body())
        self.assertEqual(self.db.query(PushSubscription).count(), 1)
        self.user_id = 2
        self.client.post("/api/push/subscribe", json=self.body())
        self.assertEqual(self.db.query(PushSubscription).one().user_id, 2)

    def test_unsupported_endpoint_is_refused(self):
        r = self.client.post("/api/push/subscribe", json=self.body("https://169.254.169.254/x"))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.db.query(PushSubscription).count(), 0)

    def test_subscribe_unavailable_without_keys(self):
        with patch.object(push_router.settings, "VAPID_PRIVATE_KEY", ""):
            self.assertEqual(self.client.post("/api/push/subscribe", json=self.body()).status_code, 503)

    def test_device_limit_keeps_the_newest(self):
        for i in range(push.MAX_DEVICES_PER_USER + 2):
            self.client.post("/api/push/subscribe", json=self.body(f"https://fcm.googleapis.com/fcm/send/d{i}"))
        endpoints = {s.endpoint for s in self.db.query(PushSubscription)}
        self.assertEqual(len(endpoints), push.MAX_DEVICES_PER_USER)
        self.assertIn(f"https://fcm.googleapis.com/fcm/send/d{push.MAX_DEVICES_PER_USER + 1}", endpoints)

    def test_unsubscribe_only_removes_own_device(self):
        self.client.post("/api/push/subscribe", json=self.body())
        self.user_id = 2
        self.client.post("/api/push/unsubscribe", json={"endpoint": GOOD})
        self.assertEqual(self.db.query(PushSubscription).count(), 1)
        self.user_id = 1
        self.client.post("/api/push/unsubscribe", json={"endpoint": GOOD})
        self.assertEqual(self.db.query(PushSubscription).count(), 0)

    def test_test_notification_needs_a_device_and_reports_delivery(self):
        self.assertEqual(self.client.post("/api/push/test").status_code, 404)
        self.client.post("/api/push/subscribe", json=self.body())
        with patch.object(push, "deliver_to_user", return_value=1) as deliver:
            r = self.client.post("/api/push/test")
        self.assertEqual(r.json(), {"sent": 1})
        self.assertEqual(deliver.call_args[0][0], 1)
        with patch.object(push, "deliver_to_user", return_value=0):
            self.assertEqual(self.client.post("/api/push/test").status_code, 502)


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        Session = sessionmaker(bind=self.engine)
        self.db = Session()
        self.db.add(User(id=1, email="a@example.com", hashed_password="x"))
        for n in ("live", "dead", "flaky"):
            self.db.add(PushSubscription(user_id=1, endpoint=f"https://fcm.googleapis.com/fcm/send/{n}",
                                         p256dh="p", auth="a"))
        self.db.commit()
        for target, value in ((push.settings, ("VAPID_PUBLIC_KEY", "pub")), (push.settings, ("VAPID_PRIVATE_KEY", "priv"))):
            p = patch.object(target, value[0], value[1]); p.start(); self.addCleanup(p.stop)
        p = patch("app.database.SessionLocal", Session); p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def test_gone_devices_are_forgotten_and_others_kept(self):
        results = {"live": "ok", "dead": "gone", "flaky": "error"}
        with patch.object(push, "send", side_effect=lambda sub, payload: results[sub["endpoint"].rsplit("/", 1)[1]]):
            sent = push.deliver_to_user(1, {"title": "t"})
        self.assertEqual(sent, 1)
        self.db.expire_all()
        remaining = {s.endpoint.rsplit("/", 1)[1] for s in self.db.query(PushSubscription)}
        self.assertEqual(remaining, {"live", "flaky"})

    def test_nothing_sent_when_keys_missing(self):
        with patch.object(push.settings, "VAPID_PRIVATE_KEY", ""), patch.object(push, "send") as send:
            self.assertEqual(push.deliver_to_user(1, {}), 0)
        send.assert_not_called()

    def test_send_maps_provider_errors(self):
        from pywebpush import WebPushException
        gone = WebPushException("gone", response=MagicMock(status_code=410))
        with patch("pywebpush.webpush", side_effect=gone):
            self.assertEqual(push.send({"endpoint": "x", "keys": {}}, {}), "gone")
        with patch("pywebpush.webpush", side_effect=RuntimeError("boom")):
            self.assertEqual(push.send({"endpoint": "x", "keys": {}}, {}), "error")
        with patch("pywebpush.webpush") as sender:
            self.assertEqual(push.send({"endpoint": "x", "keys": {}}, {"title": "t"}), "ok")
        self.assertEqual(sender.call_args.kwargs["vapid_claims"]["sub"], push.settings.VAPID_SUBJECT)

    def test_call_alert_includes_push_with_privacy(self):
        hidden = call_alerts.build_message("+14075550123", "Dentist", call_alerts.ROUTINE, "https://x", True)["push"]
        shown = call_alerts.build_message("+14075550123", "Dentist", call_alerts.ROUTINE, "https://x", False)["push"]
        self.assertNotIn("4075550123", hidden["body"])
        self.assertIn("+14075550123", shown["body"])
        plan = {"from_number": "", "summary": "", "risk": "unclear", "app_url": "", "hide_details": True,
                "sms_to": None, "sms_from": "", "email_to": None, "push_user_id": 1}
        with patch.object(call_alerts.push, "deliver_to_user") as deliver:
            call_alerts.deliver(plan)
        deliver.assert_called_once()
        self.assertEqual(deliver.call_args[0][0], 1)


if __name__ == "__main__":
    unittest.main()


class PwaFilesTest(unittest.TestCase):
    def test_service_worker_and_manifest_are_served_from_the_root(self):
        from app.main import app
        client = TestClient(app)
        sw = client.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertIn("javascript", sw.headers["content-type"])
        self.assertEqual(sw.headers["service-worker-allowed"], "/")
        self.assertEqual(sw.headers["cache-control"], "no-cache")
        self.assertIn("showNotification", sw.text)
        manifest = client.get("/manifest.webmanifest")
        self.assertEqual(manifest.status_code, 200)
        data = manifest.json()
        self.assertEqual(data["display"], "standalone")
        self.assertTrue(all(client.get(icon["src"]).status_code == 200 for icon in data["icons"]))


class IconTest(unittest.TestCase):
    def test_icons_suit_each_platform(self):
        from PIL import Image
        static = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
        # iOS paints transparent pixels black, so the Home Screen icon must be opaque and square.
        touch = Image.open(os.path.join(static, "apple-touch-icon.png"))
        self.assertEqual(touch.size, (180, 180))
        self.assertEqual(touch.mode, "RGB")
        # Android's status-bar badge uses only the transparency, so it needs a clear background.
        badge = Image.open(os.path.join(static, "badge-96.png")).convert("RGBA")
        self.assertEqual(badge.getpixel((0, 0))[3], 0)
        self.assertGreater(badge.getpixel((48, 30))[3], 200)
        maskable = Image.open(os.path.join(static, "icon-maskable-512.png"))
        self.assertEqual(maskable.mode, "RGB")
        from app.main import app
        manifest = TestClient(app).get("/manifest.webmanifest").json()
        self.assertIn("maskable", {i["purpose"] for i in manifest["icons"]})
        self.assertIn("/static/badge-96.png", open(os.path.join(static, "sw.js")).read())


class InstallPromptPlacementTest(unittest.TestCase):
    def test_prompt_is_on_the_dashboard_and_the_final_setup_screen(self):
        static = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
        portal = open(os.path.join(static, "client-portal.html")).read()
        setup = open(os.path.join(static, "setup.html")).read()
        for page in (portal, setup):
            self.assertIn("/static/install-prompt.js", page)
            self.assertIn('id="install-prompt"', page.replace("id: 'install-prompt'", 'id="install-prompt"'))
        self.assertIn("RootCallerInstall.render", setup)
