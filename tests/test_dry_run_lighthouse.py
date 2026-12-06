"""Replay both bundled main quests through the engine without a model."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from talestate import Session
from talestate.dry_run import run_script


WORLDS = Path(__file__).resolve().parents[1] / "worlds"


class DryRunMainQuests(unittest.TestCase):
    def test_lighthouse_delivers_medicine_then_returns_for_compass(self):
        with TemporaryDirectory() as data:
            game = Session(WORLDS / "lighthouse", data)
            with patch.object(game.provider, "json_reply", side_effect=AssertionError("Unexpected model call")) as model:
                run_script(game, [
                    {"type": "assert_state", "day": 1, "location": "home",
                     "inventory": [], "quests": {"deliver_medicine": "available"}},
                    {"type": "move", "location": "village"},
                    {"type": "perform", "action_id": "accept_delivery", "npc_accepted": True},
                    {"type": "assert_state", "inventory": ["medicine"], "quests": {"deliver_medicine": "active"}},
                    {"type": "move", "location": "lighthouse"},
                    {"type": "perform", "action_id": "deliver_medicine", "npc_accepted": True},
                    {"type": "assert_state", "day": 1, "location": "lighthouse", "inventory": [],
                     "quests": {"deliver_medicine": "completed", "visit_keeper_tomorrow": "active"},
                     "condition": {"op": "owned_by", "item": "medicine", "entity": "keeper"}},
                    {"type": "assert_state", "condition": {"op": "day", "value": 2}, "condition_expected": False},
                    {"type": "move", "location": "village"},
                    {"type": "move", "location": "home"},
                    {"type": "perform", "action_id": "wait_evening"},
                    {"type": "sleep"},
                    {"type": "assert_state", "day": 2, "location": "home",
                     "quests": {"visit_keeper_tomorrow": "active"}},
                    {"type": "move", "location": "village"},
                    {"type": "move", "location": "lighthouse"},
                    {"type": "perform", "action_id": "collect_compass", "npc_accepted": True},
                    {"type": "assert_state", "day": 2, "location": "lighthouse", "inventory": ["compass"],
                     "quests": {"deliver_medicine": "completed", "visit_keeper_tomorrow": "completed"},
                     "condition": {"op": "attribute", "entity": "player", "attribute": "coins", "value": 5}},
                ])
                model.assert_not_called()
            self.assertFalse(game.view()["model_enabled"])
            self.assertEqual(game.snapshot(), Session.open_save(game.session_dir).snapshot())
            with self.assertRaisesRegex(AssertionError, "Step 1.*collect_compass.*unavailable"):
                run_script(game, [{"type": "perform", "action_id": "collect_compass", "npc_accepted": True}])

    def test_star_academy_registers_permit_reads_the_ledger_and_aligns_tower(self):
        with TemporaryDirectory() as data:
            game = Session(WORLDS / "star_academy", data)
            with patch.object(game.provider, "json_reply", side_effect=AssertionError("Unexpected model call")) as model:
                run_script(game, [
                    {"type": "move", "location": "court"},
                    {"type": "perform", "action_id": "issue_transcription_permit", "npc_accepted": True},
                    {"type": "assert_state", "inventory": ["transcription_permit"]},
                    {"type": "move", "location": "archive"},
                    {"type": "perform", "action_id": "register_transcription_permit", "npc_accepted": True},
                    {"type": "perform", "action_id": "read_calibration_ledger"},
                    {"type": "assert_state", "inventory": [],
                     "quests": {"read_the_ring": "completed", "align_the_tower": "active"}},
                    {"type": "move", "location": "court"},
                    {"type": "move", "location": "tower"},
                    {"type": "perform", "action_id": "align_tower_ring"},
                    {"type": "assert_state", "day": 1, "location": "tower", "quests": {"align_the_tower": "completed"}},
                ])
                model.assert_not_called()
