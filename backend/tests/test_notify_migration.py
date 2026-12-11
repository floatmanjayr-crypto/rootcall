import importlib.util
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "b7d2f4a91c36_notify_mode.py"


class NotifyMigrationTest(unittest.TestCase):
    def run_upgrade(self, connection):
        spec = importlib.util.spec_from_file_location("notify_mode_migration", MIGRATION)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with Operations.context(MigrationContext.configure(connection)):
            module.upgrade()

    def test_existing_customers_keep_their_current_behavior_and_rerun_is_safe(self):
        engine = sa.create_engine("sqlite://")
        with engine.begin() as c:
            c.execute(sa.text("create table rootcall_configs (id integer primary key, client_cell varchar)"))
            c.execute(sa.text("create table calls (id integer primary key)"))
            c.execute(sa.text("insert into rootcall_configs (client_cell) values ('+12025550102'), ('')"))
            self.run_upgrade(c)
            c.execute(sa.text("update rootcall_configs set call_handling_mode = 'screen_and_notify'"))
            self.run_upgrade(c)  # second run must not overwrite choices
            rows = c.execute(sa.text(
                "select client_cell, call_handling_mode, transfer_number, live_transfer_enabled "
                "from rootcall_configs order by id")).fetchall()
        self.assertEqual(rows[0], ("+12025550102", "screen_and_notify", "+12025550102", 1))
        self.assertEqual(rows[1], ("", "screen_and_notify", None, 0))
