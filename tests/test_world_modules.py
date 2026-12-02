"""Regressions for authoring, scene constraints, and route previews."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from talestate.engine import ActionError
from talestate.session import Session
from talestate.travel import TravelMap
from tools.world_builder.builder import compile, export, generate, preview


class WorldModules(TestCase):
    def test_builder_repairs_a_backwards_duplicate_road_and_bad_stat_range(self):
        fixed = preview()
        fixed["definition"]["scenario"] = {
            "character_stats": [{"id": "reasoning", "label": "推理", "min": 0, "max": 10, "default": 5}],
        }
        broken = deepcopy(fixed)
        road = broken["definition"]["map"]["routes"][0]
        broken["definition"]["map"]["routes"].append({**road, "from": road["to"], "to": road["from"]})
        broken["definition"]["scenario"]["character_stats"][0]["default"] = 12
        feedback = []

        def respond(payload, *_):
            if len(payload["messages"]) == 2:
                return broken, {"total_tokens": 3}
            feedback.append(payload["messages"][-1]["content"])
            return fixed, {"total_tokens": 4}

        with patch("tools.world_builder.builder._request_draft", side_effect=respond) as api:
            repaired = generate(fixed["sources"], world_id="repair-check")
        self.assertEqual(api.call_count, 2)
        self.assertIn("/map/routes/", feedback[0])
        self.assertIn("/scenario/character_stats/0", feedback[0])
        self.assertEqual(repaired["generation"]["usage"]["total_tokens"], 7)
        self.assertEqual(compile(repaired)["definition"]["world_id"], "repair-check")

    def test_opening_and_public_blocker_preserve_the_scene_state(self):
        draft = preview()
        world = draft["definition"]
        player = next(row for row in world["entities"] if row["kind"] == "player")
        player["attributes"].update(shift=0, permit=0, reviewed=0)
        world["actions"].extend([
            {"id": "begin", "name": "开始值班", "actor": player["id"], "target": player["id"],
             "intent": "start", "duration_minutes": 0, "preconditions": [],
             "effects": [{"op": "add_attribute", "entity": player["id"], "attribute": "shift", "amount": 1}]},
            {"id": "check_record", "name": "核对登记簿", "actor": player["id"], "target": player["location"],
             "intent": "investigate", "duration_minutes": 5,
             "preconditions": [{"op": "at", "entity": player["id"], "location": player["location"]},
                               {"op": "attribute", "entity": player["id"], "attribute": "permit", "compare": "gte", "value": 1,
                                "blocked_hint": "缺少调阅许可。可以先找管理员登记。"},
                               {"op": "attribute", "entity": player["id"], "attribute": "reviewed", "compare": "eq", "value": 0}],
             "effects": [{"op": "add_attribute", "entity": player["id"], "attribute": "reviewed", "amount": 1}]},
        ])
        world["scenario"] = {"begin_action": "begin", "character_stats": [],
                             "character_creation": {"professions": [{"id": "reader", "label": "阅读员"}]},
                             "prologue": [{"title": "开场", "text": "今天轮到你清点档案。", "narration_only": True}]}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            exported = export(compile(draft), root / "world")
            self.assertTrue(any("场景图" in warning for warning in exported["media_warnings"]))
            game = Session(exported["world"], root / "play", guided_opening=True)
            game.create_character("艾拉・科尔", "reader")
            self.assertEqual(game.view()["player"]["name"], "艾拉·科尔")
            self.assertFalse(game.view()["scenario"]["show_stats"])
            self.assertEqual(game.view()["character_stats"], [])
            with self.assertRaises(ActionError):
                game.take_turn("核对登记簿")
            self.assertEqual(game.perform("prologue.continue"), [])
            state = game.snapshot()
            with self.assertRaisesRegex(ActionError, "缺少调阅许可"):
                game.take_turn("核对登记簿")
            self.assertEqual(game.snapshot(), state)
            self.assertNotIn("check_record", {row["id"] for row in game.view()["actions"]})
            self.assertEqual(Session.open_save(game.session_dir).snapshot(), state)
            game.configure("http://example.invalid/v1", "", "mock")
            with patch.object(game.provider, "json_reply", return_value={
                "mode": "scene", "action_id": None, "blocked_action_id": "check_record",
            }) as reply:
                with self.assertRaisesRegex(ActionError, "缺少调阅许可"):
                    game.take_turn("我想先把这本登记簿查一遍")
                self.assertEqual(game.snapshot(), state)
                game.engine.state["entities"][player["id"]]["attributes"]["reviewed"] = 1
                game.take_turn("我想先把这本登记簿查一遍")
                self.assertEqual(reply.call_args.args[1]["blocked_actions"], [])

    def test_affordable_detour_and_unaffordable_fastest_route(self):
        graph = TravelMap({})
        routes = [{"from": start, "to": end, "distance_km": 1,
                   "options": {"bus": {"minutes": minutes, "cost": cost}}}
                  for start, end, minutes, cost in (
                      ("office", "crossing", 3, 1), ("crossing", "home", 3, 4),
                      ("crossing", "park", 4, 1), ("park", "home", 4, 1),
                  )]
        actions = [{"id": "travel.bus.crossing", "travel_mode": "bus", "target": "crossing"}]
        plans = graph.itineraries("office", "home", "bus", routes, actions, 3, [])
        self.assertEqual([(row["minutes"], row["cost"], row["shortfall"]) for row in plans],
                         [(11, 3, 0), (6, 5, 2)])
        self.assertEqual(plans[0]["first_action"], "travel.bus.crossing")
