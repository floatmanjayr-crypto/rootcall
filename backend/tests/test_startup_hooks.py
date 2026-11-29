import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("OPENAI_API_KEY", "test-unused-key")
os.environ.setdefault("TELNYX_API_KEY", "test-unused-key")
os.environ.setdefault("RETELL_API_KEY", "test-unused-key")
os.environ.setdefault("JWT_SECRET_KEY", "test-only-startup-signing-key-0123456789")

import app.main as main_module

LEGAL_VARS = ["LEGAL_ENTITY_NAME", "LEGAL_ADDRESS", "LEGAL_EMAIL", "PRIVACY_EMAIL", "COMPLIANCE_EMAIL"]


class StartupHooksTest(unittest.TestCase):
    def test_missing_legal_details_are_logged_and_never_stop_the_app_starting(self):
        cleared = {name: "" for name in LEGAL_VARS}
        with patch.dict(os.environ, cleared):
            with self.assertLogs("app.main", level="WARNING") as logged:
                main_module.warn_about_unfilled_legal_details()
        self.assertIn("LEGAL_ENTITY_NAME", logged.output[0])

    def test_nothing_is_logged_when_every_detail_is_set(self):
        filled = {name: "set" for name in LEGAL_VARS}
        with patch.dict(os.environ, filled):
            with self.assertNoLogs("app.main", level="WARNING"):
                main_module.warn_about_unfilled_legal_details()

    def test_every_startup_hook_is_registered_and_callable(self):
        names = [handler.__name__ for handler in main_module.app.router.on_startup]
        self.assertIn("warn_about_unfilled_legal_details", names)
        self.assertIn("apply_pending_schema_upgrades", names)


if __name__ == "__main__":
    unittest.main()
