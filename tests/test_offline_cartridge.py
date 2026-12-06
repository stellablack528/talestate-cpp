"""Player-facing offline play, turn diagnostics, and world cartridge round-trips."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from talestate import Session
from talestate.engine import ActionError
from talestate.provider import ModelError, ModelUnavailable
from tools.world_builder import export_cartridge, import_world
from tools.world_builder.builder import BuilderError


LIGHTHOUSE = Path(__file__).resolve().parents[1] / "worlds" / "lighthouse"


class OfflinePlay(unittest.TestCase):
    def test_lighthouse_through_real_offline_play_entry_points(self):
        with TemporaryDirectory() as data:
            game = Session(LIGHTHOUSE, data)
            with patch.object(game.provider, "json_reply", side_effect=AssertionError("Unexpected model call")) as model:
                game.take_turn("前往村庄")
                self.assertEqual(game.view()["state_diff"]["location"], {"before": "home", "after": "village"})
                lines = game.take_turn("有什么委托吗？", npc_id="villager")
                self.assertTrue(any("接下送药委托" in row["text"] for row in lines))
                self.assertEqual(game.engine.state["quests"]["deliver_medicine"], "available")
                lines = game.take_turn("接下送药委托", npc_id="villager")
                self.assertTrue(any("拜托你" in row["text"] for row in lines))
                diff = game.view()["state_diff"]
                self.assertEqual(diff["inventory"], {"added": ["medicine"], "removed": []})
                self.assertEqual(diff["quests"]["deliver_medicine"], {"before": "available", "after": "active"})
                self.assertGreater(diff["npc_memory"]["villager"]["observations"]["added"], 0)
                self.assertEqual(game.view()["action_rejection"], None)

                before = game.snapshot()
                with self.assertRaises(ActionError):
                    game.take_turn("把给奥多的药包送给马丁")
                self.assertEqual(game.snapshot(), before)
                self.assertEqual(game.view()["state_diff"], {})

                game.take_turn("前往灯塔")
                lines = game.take_turn("把药包交给奥多")
                self.assertTrue(any("我收到了" in row["text"] for row in lines))
                self.assertEqual(game.engine.state["quests"]["deliver_medicine"], "completed")
                self.assertEqual(game.view()["state_diff"]["inventory"]["removed"], ["medicine"])
                game.perform("travel.village")
                game.buy("merchant", "shop_bread")
                lines = game.take_turn("把燕麦面包送给阿黛拉")
                self.assertTrue(any("燕麦面包我收下了" in row["text"] for row in lines))
                self.assertEqual(game.engine.state["owners"]["shop_bread"], "villager")
                game.take_turn("前往家")
                game.perform("wait_evening")
                game.take_turn("睡到明早")
                self.assertEqual(game.view()["state_diff"]["day"], {"before": 1, "after": 2})
                game.perform("travel.village")
                game.perform("travel.lighthouse")
                game.take_turn("接受奥多的旧罗盘")
                self.assertEqual(game.engine.state["quests"]["visit_keeper_tomorrow"], "completed")
                self.assertEqual(game.engine.state["owners"]["compass"], "player")
                model.assert_not_called()

    def test_rejected_proposal_is_structured_and_clears_on_next_success(self):
        with TemporaryDirectory() as data:
            game = Session(LIGHTHOUSE, data)
            before = game.snapshot()
            with self.assertRaises(ActionError) as error:
                game.perform("deliver_medicine")
            self.assertEqual(error.exception.rejection["code"], "PRECONDITION_FAILED")
            self.assertIn("核对任务说明", game.view()["action_rejection"]["feedback"])
            self.assertEqual(game.snapshot(), before)

            game.configure("http://example.invalid/v1", "", "mock")
            with patch.object(game.provider, "json_reply", return_value={"action_id": "invented"}):
                with self.assertRaises(ModelError):
                    game.take_turn("凭空完成任务")
            self.assertEqual(game.snapshot(), before)
            self.assertEqual(game.view()["state_diff"], {})
            self.assertEqual(game.view()["action_rejection"]["code"], "INVALID_PROPOSAL")
            game.perform("travel.village")
            self.assertIsNone(game.view()["action_rejection"])

    def test_timeout_during_intent_and_role_work_reuses_confirmed_local_rules(self):
        with TemporaryDirectory() as data:
            game = Session(LIGHTHOUSE, data)
            game.configure("http://example.invalid/v1", "", "mock")
            game.perform("travel.village")
            with patch.object(game.provider, "json_reply", side_effect=ModelUnavailable("timeout")) as reply:
                game.take_turn("接下送药委托", npc_id="villager")
                self.assertEqual(reply.call_count, 1)
            self.assertEqual(game.engine.state["owners"]["medicine"], "player")
            game.perform("travel.lighthouse")
            with patch.object(game.provider, "json_reply", side_effect=ModelUnavailable("timeout")):
                game.perform("deliver_medicine")
            self.assertEqual(game.engine.state["owners"]["medicine"], "keeper")
            self.assertEqual(game.engine.state["entities"]["player"]["attributes"]["coins"], 5)


class WorldCartridge(unittest.TestCase):
    def test_cartridge_restores_definition_seeds_and_media(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "coast.zip"
            result = export_cartridge(LIGHTHOUSE, archive)
            with ZipFile(archive) as package:
                self.assertIn("world.json", package.namelist())
                self.assertIn("npcs/keeper.json", package.namelist())
                self.assertIn("media/manifest.json", package.namelist())
                self.assertNotIn("session.json", package.namelist())
                self.assertEqual(result["files"], len(package.namelist()))
            unpacked = root / "coast"
            original = import_world(LIGHTHOUSE)
            self.assertEqual(import_world(archive), original)
            self.assertEqual(import_world(archive, directory=unpacked), original)
            media = Path("media/manifest.json")
            self.assertEqual((unpacked / media).read_bytes(), (LIGHTHOUSE / media).read_bytes())
            self.assertEqual(Session(unpacked, root / "play").view()["location"]["id"], "home")

    def test_bad_format_revision_and_paths_leave_no_installed_world(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "invalid.zip"
            for name, definition, expected in (
                ("world.json", {"format": "world-definition/v2", "revision": 1}, "/format"),
                ("world.json", {"format": "world-definition/v1", "revision": 0}, "/revision"),
                ("media/../outside.txt", {}, "无效文件路径"),
            ):
                with self.subTest(name=name, expected=expected):
                    with ZipFile(archive, "w") as package:
                        package.writestr(name, json.dumps(definition))
                    with self.assertRaisesRegex(BuilderError, expected):
                        import_world(archive, directory=root / "world")
                    self.assertFalse((root / "world").exists())
                    self.assertFalse((root / "outside.txt").exists())
