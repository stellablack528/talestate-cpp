"""Daily Storylet selection, time previews, and recovery after a closed window."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from talestate import Session
from talestate.engine import ActionError, Engine
from tools.world_builder.builder import compile, export, preview, validate


WORLDS = Path(__file__).resolve().parents[1] / "worlds"
CLOSED = "灯塔已关门，明早可以再来交药。"


def slot(start, end, location, **settings):
    return {"start_minute": start, "end_minute": end, "location_id": location, **settings}


def npc(world, npc_id):
    return next(row for row in world["entities"] if row["id"] == npc_id)


class DynamicSchedule(TestCase):
    def test_storylet_selection_uses_priority_then_condition_then_declaration_order(self):
        world = preview()["definition"]
        npc(world, "keeper")["schedule"] = [
            slot(0, 1440, "lighthouse"),
            slot(720, 900, "village", priority=1),
            slot(720, 900, "home", priority=1, condition={"op": "day", "value": 1}),
            slot(720, 900, "forest", priority=1, condition={"op": "day", "value": 1}),
            slot(750, 780, None, priority=2,
                 condition={"op": "quest_status", "quest": "deliver_medicine", "value": "active"}),
        ]
        engine = Engine(world)
        self.assertEqual(engine.entity_location("keeper"), "lighthouse")
        self.assertNotIn("keeper", engine.present_npcs())
        engine.state["minute"] = 240  # 12:00
        self.assertIn("keeper", engine.present_npcs())
        engine.state["minute"] = 270  # 12:30
        self.assertIn("keeper", engine.present_npcs())
        engine.state["quests"]["deliver_medicine"] = "active"
        self.assertNotIn("keeper", engine.present_npcs())
        self.assertIsNone(engine.entity_location("keeper"))
        engine.state["minute"] = 300  # 13:00, end is excluded
        self.assertIn("keeper", engine.present_npcs())

    def test_night_rollover_reloads_seed_schedule_and_legacy_world_stays_compatible(self):
        draft = preview()
        draft["npc_seeds"]["keeper"]["schedule"] = [slot(480, 540, "home"), slot(540, 1440, None)]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = export(compile(draft), root / "world")["world"]
            game = Session(path, root / "play")
            self.assertIn("keeper", game.engine.present_npcs())
            game.perform("wait")
            self.assertNotIn("keeper", game.engine.present_npcs())
            game.perform("wait_evening")
            before = game.engine.state["minute"]
            sleep = next(row for row in game.view()["actions"] if row["id"] == "sleep")
            self.assertEqual(sleep["arrival_label"], "第 2 天 上午 08:00")
            game.perform("sleep")
            self.assertEqual(game.engine.state["minute"] - before, sleep["estimated_minutes"])
            self.assertIn("keeper", game.engine.present_npcs())
            restored = Session.open_save(game.session_dir)
            self.assertIn("keeper", restored.engine.present_npcs())

            legacy = Session(WORLDS / "lighthouse", root / "play")
            legacy.perform("travel.village")
            self.assertEqual(legacy.engine.entity_location("keeper"), "lighthouse")
            legacy.take_turn("你好", npc_id="villager")
            self.assertEqual(legacy.engine.clock()["label"], "08:35")
            self.assertEqual(legacy.view()["locked_npcs"], {})

    def test_curfew_window_locks_action_without_mutation_and_late_delivery_still_completes(self):
        draft = preview()
        world = draft["definition"]
        npc(world, "keeper")["schedule"] = [
            slot(0, 1440, "lighthouse", available=False, unavailable_reason=CLOSED),
            slot(480, 600, "lighthouse", priority=1),
            slot(480, 720, "lighthouse", priority=2, condition={"op": "day", "value": 2}),
        ]
        delivery = next(row for row in world["quests"] if row["id"] == "deliver_medicine")
        delivery["deadline_minutes"] = 30
        delivery.pop("early_minutes", None)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            game = Session(export(compile(draft), root / "world")["world"], root / "play")
            travel = next(row for row in game.engine.available_actions() if row["id"] == "travel.village")
            self.assertEqual((travel["estimated_minutes"], travel["arrival_label"], travel["locked_reason"]),
                             (30, "上午 08:30", None))
            game.perform(travel["id"])
            game.perform("accept_delivery")
            game.perform("travel.lighthouse")
            view = game.view()
            self.assertNotIn("keeper", view["present_npcs"])
            self.assertIn("keeper", game.engine.present_npcs(include_unavailable=True))
            self.assertEqual(view["locked_npcs"], {"keeper": CLOSED})
            action = next(row for row in view["actions"] if row["id"] == "deliver_medicine")
            self.assertEqual((action["estimated_minutes"], action["arrival_label"], action["locked_reason"]),
                             (5, "上午 10:40", CLOSED))
            before = game.snapshot()
            for attempt in (lambda: game.perform("deliver_medicine"), lambda: game.take_turn("你好", npc_id="keeper")):
                with self.assertRaisesRegex(ActionError, CLOSED) as rejected:
                    attempt()
                self.assertEqual(rejected.exception.rejection["code"], "NPC_WINDOW_CLOSED")
                self.assertEqual(game.view()["state_diff"], {})
                self.assertEqual(game.snapshot(), before)
            game.configure("http://example.invalid/v1", "", "mock")
            with patch.object(game.provider, "json_reply", return_value={"action_id": "deliver_medicine"}) as planner:
                with self.assertRaisesRegex(ActionError, CLOSED):
                    game.take_turn("我请守塔人签收药包")
                self.assertNotIn("deliver_medicine", {row["id"] for row in planner.call_args.args[1]["actions"]})
            self.assertEqual(game.snapshot(), before)
            game.configure("", "", "")
            game.perform("travel.village")
            game.perform("travel.home")
            game.perform("wait_evening")
            game.perform("sleep")
            game.perform("travel.village")
            game.perform("travel.lighthouse")
            game.perform("deliver_medicine")
            self.assertEqual(game.engine.state["quests"]["deliver_medicine"], "completed")
            self.assertEqual(game.engine.state["owners"]["medicine"], "keeper")
            results = [e["result"] for e in game.engine.state["events"]
                       if e["type"] == "quest_feedback" and e["quest"] == "deliver_medicine"]
            self.assertEqual(results, ["overdue", "late"])

    def test_freeform_model_estimate_is_clamped_and_explicit_action_time_is_preserved(self):
        draft = preview()
        draft["definition"]["clock"]["action_costs"] = {"inquire": {"min": 20, "default": 25, "max": 30}}
        draft["definition"].setdefault("scenario", {})["choices"] = True
        with TemporaryDirectory() as directory:
            root = Path(directory)
            game = Session(export(compile(draft), root / "world")["world"], root / "play")
            observe = next(row for row in game.choices([]) if row["id"] == "observe_scene")
            self.assertEqual(observe["estimated_minutes"], 3)
            game.perform("observe_scene")
            self.assertEqual(game.engine.clock()["label"], observe["arrival_label"].split()[-1])
            game.perform("travel.village")
            game.configure("http://example.invalid/v1", "", "mock")
            with patch.object(game.provider, "json_reply", side_effect=[
                {"mode": "talk", "time_category": "inquire", "suggested_minutes": 9999},
                {"text": "我们慢慢说。"},
                {"mode": "scene", "time_category": "search", "suggested_minutes": -9, "reply": "你仔细找了一遍。"},
            ]):
                start = game.engine.state["minute"]
                game.take_turn("我想慢慢打听码头最近的变化", npc_id="villager")
                self.assertEqual(game.engine.state["minute"] - start, 30)
                start = game.engine.state["minute"]
                game.take_turn("我仔细搜寻附近")
                self.assertEqual(game.engine.state["minute"] - start, 60)
            action = next(row for row in game.view()["actions"] if row["id"] == "accept_delivery")
            self.assertEqual(action["estimated_minutes"], 5)

    def test_builder_reports_invalid_windows_and_unknown_locations_and_warns_on_ambiguous_overlap(self):
        draft = preview()
        world = deepcopy(draft["definition"])
        npc(world, "keeper")["schedule"] = [
            slot(800, 700, "lighthouse"), slot(0, 600, "missing"),
            slot(400, 700, None), slot(500, 720, "lighthouse", priority=1),
            slot(500, 720, "lighthouse", condition={"op": "day", "value": 2}),
        ]
        issues = validate(world)
        by_path = {entry["path"]: entry["severity"] for entry in issues}
        self.assertEqual(by_path, {"/entities/keeper/schedule/0": "ERROR",
                                   "/entities/keeper/schedule/1/location_id": "ERROR",
                                   "/entities/keeper/schedule/2": "WARNING"})
        draft["npc_seeds"]["keeper"]["schedule"] = [slot(-1, 600, "lighthouse")]
        self.assertTrue(any(row["path"] == "/npc_seeds/keeper/schedule/0" and row["severity"] == "ERROR"
                            for row in validate(draft["definition"], npc_seeds=draft["npc_seeds"])))
