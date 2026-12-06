"""Regressions for authoring, scene constraints, and route previews."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from talestate.dry_run import run_script
from talestate.engine import ActionError
from talestate.session import Session
from talestate.travel import TravelMap
from tools.world_builder.builder import BuilderError, compile, export, generate, preview, validate

WORLDS = Path(__file__).resolve().parents[1] / "worlds"


class WorldModules(TestCase):
    def test_static_check_reports_broken_road_reference_and_declared_missing_media(self):
        draft = preview()
        world = draft["definition"]
        world["map"]["routes"][0]["to"] = "missing_dock"
        world["quests"][0]["metadata"] = {"item_id": "missing_package"}
        world["events"] = [{"location_id": "missing_hall"}]
        draft["npc_seeds"]["villager"]["initial_memories"][0]["npc_id"] = "missing_npc"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "media").mkdir()
            (root / "media" / "manifest.json").write_text(json.dumps({
                "backgrounds": {"home": {"file": "media/backgrounds/absent.png"}},
                "portraits": {"villager.neutral": "media/portraits/absent.png"},
                "bgm": {"shore": "media/audio/absent.wav"},
            }), encoding="utf-8")
            issues = validate(world, world_dir=root, npc_seeds=draft["npc_seeds"])
            errors = {row["path"]: row["code"] for row in issues if row["severity"] == "ERROR"}
            self.assertEqual(errors, {
                "/map/routes/0/to": "UNKNOWN_REFERENCE",
                "/quests/0/metadata/item_id": "UNKNOWN_REFERENCE",
                "/events/0/location_id": "UNKNOWN_REFERENCE",
                "/npc_seeds/villager/initial_memories/0/npc_id": "UNKNOWN_REFERENCE",
                "/media/manifest.json/backgrounds/home": "MISSING_MEDIA",
                "/media/manifest.json/portraits/villager.neutral": "MISSING_MEDIA",
                "/media/manifest.json/bgm/shore": "MISSING_MEDIA",
            })
            self.assertTrue(all(set(row) == {"severity", "code", "path", "message"} for row in issues))
            with self.assertRaises(BuilderError):
                compile(draft, world_dir=root)
            with self.assertRaises(BuilderError):
                export(compile(preview()), root)
            self.assertFalse((root / "world.json").exists())
            self.assertFalse((root / "npcs").exists())

    def test_unreachable_location_warns_but_world_can_export_and_load(self):
        draft = preview()
        world = draft["definition"]
        world["locations"].append({"id": "island", "name": "海岛"})
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = compile(draft)
            self.assertEqual([(row["severity"], row["code"], row["path"]) for row in bundle["diagnostics"]],
                             [("WARNING", "UNREACHABLE_LOCATION", "/locations/island")])
            result = export(bundle, root / "world")
            self.assertIn(bundle["diagnostics"][0], result["diagnostics"])
            self.assertEqual(Session(result["world"], root / "play").view()["location"]["id"], world["clock"]["home"])
        world["locations"].append({"id": "jetty", "name": "码头"})
        world["map"]["routes"].append({"from": "island", "to": "jetty", "distance_km": 0.5})
        with self.assertRaises(BuilderError) as error:
            compile(draft)
        self.assertIn("ISOLATED_ROUTE", {row["code"] for row in error.exception.issues})

    def test_bundled_worlds_have_no_static_errors(self):
        for world_dir in (WORLDS / "lighthouse", WORLDS / "star_academy"):
            with self.subTest(world=world_dir.name):
                world = json.loads((world_dir / "world.json").read_text(encoding="utf-8"))
                self.assertEqual([row for row in validate(world, world_dir=world_dir)
                                  if row["severity"] == "ERROR"], [])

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
        stat = "/definition/scenario/character_stats/0/default"

        def respond(payload, *_):
            if not feedback and payload["max_tokens"] == 12000:
                return broken, {"total_tokens": 3}
            feedback.append(json.loads(payload["messages"][-1]["content"]))
            return {"patch": [{"op": "replace", "path": stat, "value": 5}]}, {"total_tokens": 4}

        with patch("tools.world_builder.builder._request_json", side_effect=respond) as api:
            repaired = generate(fixed["sources"], world_id="repair-check")
        self.assertEqual(api.call_count, 2)
        self.assertEqual(set(feedback[0]["allowed_edits"]), {stat})
        self.assertEqual(feedback[0]["allowed_edits"][stat]["context"]["max"], 10)
        self.assertEqual(repaired["definition"]["map"]["routes"], fixed["definition"]["map"]["routes"])
        self.assertEqual(repaired["generation"]["repair"]["local_duplicate_routes_removed"], 1)
        self.assertEqual(repaired["generation"]["usage"]["total_tokens"], 7)
        self.assertEqual(compile(repaired)["definition"]["world_id"], "repair-check")

    def test_repair_rejects_unrelated_edits_and_revalidates_the_whole_draft(self):
        draft = preview()
        draft["definition"]["map"]["routes"][0]["to"] = "unknown_location"
        draft["definition"]["actions"][0]["duration_minutes"] = -1
        effects = "/definition/actions/0/duration_minutes"
        endpoint = "/definition/map/routes/0/to"
        location = preview()["definition"]["map"]["routes"][0]["to"]
        request = "tools.world_builder.builder._request_json"
        responses = [
            (draft, {}),
            ({"patch": [{"op": "replace", "path": effects, "value": 5},
                        {"op": "replace", "path": "/definition/title", "value": "越权改标题"}]}, {}),
            ({"patch": [{"op": "replace", "path": effects, "value": -9}]}, {}),
        ]
        with patch(request, side_effect=responses) as api:
            with self.assertRaises(BuilderError) as caught:
                generate(draft["sources"])
        self.assertEqual(api.call_count, 3)
        original = caught.exception.draft
        self.assertEqual(original["definition"]["title"], draft["definition"]["title"])
        self.assertEqual(original["definition"]["map"]["routes"][0]["to"], "unknown_location")
        self.assertEqual(original["definition"]["actions"][0]["duration_minutes"], -1)
        with self.assertRaises(BuilderError):
            compile(original)

        with patch(request, side_effect=[
            (draft, {}),
            ({"patch": [{"op": "replace", "path": effects, "value": 5}]}, {}),
            ({"patch": [{"op": "replace", "path": endpoint, "value": location}]}, {}),
        ]):
            repaired = generate(draft["sources"])
        self.assertEqual(compile(repaired)["definition"]["map"]["routes"][0]["to"], location)
        self.assertEqual(repaired["definition"]["title"], draft["definition"]["title"])

    def test_patch_fills_missing_seed_profile_and_repairs_only_the_invalid_memory(self):
        sample = preview()
        broken = deepcopy(sample)
        seed = broken["npc_seeds"]["keeper"]
        profile = seed.pop("profile")
        memory = seed["initial_memories"][0]
        text = memory["text"]
        memory["text"] = {"unexpected": text}
        prefix = "/npc_seeds/keeper"
        edits = [
            {"op": "add", "path": f"{prefix}/profile", "value": profile},
            {"op": "replace", "path": f"{prefix}/initial_memories/0/text", "value": text},
        ]
        with patch("tools.world_builder.builder._request_json", side_effect=[
            (broken, {}), ({"patch": edits}, {}),
        ]) as api:
            repaired = generate(sample["sources"])
        payload = api.call_args.args[0]
        sent = json.loads(payload["messages"][-1]["content"])
        self.assertEqual(set(sent["allowed_edits"]), {edit["path"] for edit in edits})
        self.assertEqual(compile(repaired)["npc_seeds"], sample["npc_seeds"])
        self.assertNotIn("profile", seed)

    def test_empty_patch_keeps_original_draft_and_records_usage(self):
        draft = preview()
        draft["definition"]["actions"][0]["duration_minutes"] = -1
        with patch("tools.world_builder.builder._request_json", side_effect=[
            (draft, {"total_tokens": 12}), ({"patch": []}, {"total_tokens": 2}),
        ]) as api, self.assertRaises(BuilderError) as failed:
            generate(draft["sources"])
        self.assertEqual(api.call_count, 2)
        self.assertEqual(failed.exception.draft["definition"], draft["definition"])
        self.assertEqual(failed.exception.draft["generation"]["usage"]["total_tokens"], 14)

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
            run_script(game, [{"type": "create_character", "name": "艾拉・科尔", "profession_id": "reader"},
                              {"type": "assert_state", "location": player["location"],
                               "condition": {"op": "profession", "value": "reader"}}])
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
