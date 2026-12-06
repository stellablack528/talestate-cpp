"""Time jumps commit the local world and trusted topics require witnessed evidence."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from talestate import Session
from talestate.engine import ActionError
from talestate.story import create_errand


WORLDS = Path(__file__).resolve().parents[1] / "worlds"


class Model:
    configured = True
    usage = {}

    def __init__(self):
        self.director = None
        self.context = None
        self.action = None
        self.timeout = False

    def json_reply(self, instructions, context):
        phase = context.get("phase")
        if phase == "nightly":
            return {"facts": []}
        if phase in ("night_director", "period_director"):
            self.director = context
            if self.timeout:
                raise TimeoutError("测试模型超时")
            return {"meetings": [], "visit": None}
        if "actions" in context:
            return {"action_id": self.action}
        self.context = context
        return {"text": "好。", "decision_outcome": "accept"}


class TimeAndTrust(unittest.TestCase):
    def test_three_fast_forwards_preserve_plans_and_expire_offers(self):
        for world, npc in (("lighthouse", "villager"), ("star_academy", "tutor")):
            with self.subTest(world=world), TemporaryDirectory() as data:
                game = Session(WORLDS / world, data)
                provider = game.provider = Model()
                game.memory.remember(npc, {"plans": [
                    {"id": "before_noon", "text": "整理今天的记录", "due_period": "afternoon"},
                    {"id": "tonight", "text": "收好明早要用的资料"},
                    {"id": "with_player", "text": "等玩家回报", "requires_player": True},
                ]}, "test-plan", 1)
                state = game.engine.state
                item, recipient = ("medicine", "keeper") if world == "lighthouse" else ("silver_bookmark", "student")
                create_errand(state, "expire_me", npc, recipient, game.engine.player, item, "暂时的委托", 1, expires_day=2)
                lines = game.perform("wait_next_period")
                self.assertTrue(any("到了午后" in line["text"] for line in lines))
                self.assertEqual(game.view()["clock"]["label"], "12:00")
                self.assertEqual(provider.director["settled_plans"][0]["plans"], ["整理今天的记录"])
                self.assertNotIn("visit_scheduled", [event["type"] for event in game.engine.state["events"]])
                self.assertEqual([plan["status"] for plan in game.memory.records[npc]["plans"]],
                                 ["completed", "planned", "planned"])

                for day in (2, 3, 4):
                    game.perform("wait_evening")
                    local = game.prepare_sleep()
                    game.finish_sleep(local)
                    self.assertEqual((game.view()["clock"]["day"], game.view()["clock"]["label"]), (day, "08:00"))
                    self.assertEqual(game.engine.state["quests"]["expire_me"], "expired")
                    if day == 2:
                        with self.assertRaises(ActionError):
                            game.finish_sleep(local)
                        game = Session.open_save(game.session_dir)
                        game.provider = provider
                types = [event["type"] for event in game.engine.state["events"]]
                self.assertEqual(types.count("slept"), 3)
                self.assertEqual(types.count("quest_expired"), 1)
                self.assertNotIn("npc_encounter", types)
                self.assertEqual([plan["status"] for plan in game.memory.records[npc]["plans"]],
                                 ["completed", "completed", "planned"])

    def test_timeout_keeps_the_confirmed_morning_appointment(self):
        with TemporaryDirectory() as data:
            game = Session(WORLDS / "star_academy", data)
            model = game.provider = Model()
            game.perform("travel.court")
            game.perform("ask_nora")
            game.perform("travel.dorm")
            game.perform("wait_evening")
            model.timeout = True
            game.perform("sleep")
            self.assertEqual((game.view()["clock"]["day"], game.view()["clock"]["label"]), (2, "08:00"))
            types = [event["type"] for event in game.engine.state["events"]]
            self.assertIn("night_updates_skipped", types)
            self.assertEqual(types.count("visit_scheduled"), 1)
            game.perform("travel.court")
            self.assertIn("visit.tutor_morning_review", {action["id"] for action in game.view()["actions"]})

    def test_appointment_changes_available_topic_and_survives_restore(self):
        with TemporaryDirectory() as data:
            game = Session(WORLDS / "star_academy", data)
            provider = game.provider = Model()
            visit = "visit.tutor_morning_review"
            topic = "share.tutor.copyist_marks"
            game.perform("travel.court")
            self.assertNotIn(topic, {action["id"] for action in game.view()["actions"]})
            game.perform("ask_nora")
            game.perform("travel.dorm")
            game.perform("wait_evening")
            game.finish_sleep(game.prepare_sleep())
            game.perform("travel.court")
            fork = game.snapshot()
            game.perform("wait_next_period")
            self.assertTrue(any(event["type"] == "visit_missed" for event in game.engine.state["events"]))
            self.assertEqual(game.memory.impression_context("tutor")["stance"], "谨慎")
            self.assertNotIn("tutor", game.view()["present_npcs"])
            self.assertIn("离开约见地点", game.take_turn("观察四周")[-1]["text"])
            changed = next(event for event in game.engine.state["events"] if event["type"] == "npc_plan_changed")
            self.assertTrue(any(event["event_id"] == changed["source_event_id"] and event["type"] == "visit_missed"
                                for event in game.engine.state["events"]))
            self.assertNotIn(topic, {action["id"] for action in game.view()["actions"]})
            with self.assertRaises(ActionError):
                game.perform(topic)

            game = Session.open_save(game.session_dir)
            self.assertNotIn("tutor", game.view()["present_npcs"])
            with self.assertRaisesRegex(ActionError, "不在场"):
                game.take_turn("老师，你还在等我吗？", npc_id="tutor")
            game.perform("travel.archive")
            self.assertIn("tutor", game.view()["present_npcs"])
            game.provider = provider
            game.take_turn("老师，您在查什么？", npc_id="tutor")
            self.assertEqual(provider.context["scene"]["id"], "archive")
            self.assertIn("翻查旧观象课", provider.context["npc"]["daily_state"]["activity"])
            self.assertIn(changed, game.memory.records["tutor"]["observations"])
            self.assertNotIn(changed, game.memory.records["archivist"]["observations"])
            game.perform("wait")
            game.perform("wait")
            game.perform("travel.court")
            self.assertIn("tutor", game.view()["present_npcs"])
            self.assertEqual(sum(event["type"] == "npc_plan_changed" for event in game.engine.state["events"]), 1)

            game.restore(fork)
            game.perform(visit)
            game = Session.open_save(game.session_dir)
            game.provider = provider
            self.assertFalse(any(event["type"] == "npc_plan_changed" for event in game.engine.state["events"]))
            self.assertIn(topic, {action["id"] for action in game.view()["actions"]})
            provider.action = topic
            lines = game.take_turn("你能教我辨认旧抄本上的暗记吗？", npc_id="tutor")
            self.assertTrue(any("半月" in line["text"] for line in lines))
            self.assertTrue(game.engine.condition({"op": "evidence", "match": {
                "type": "trusted_information_shared", "npc": "tutor", "topic": "copyist_marks"}}))
            self.assertFalse(any(event["type"] == "trusted_information_shared"
                                 for event in game.memory.records["student"]["observations"]))
            game = Session.open_save(game.session_dir)
            self.assertNotIn(topic, {action["id"] for action in game.view()["actions"]})

    def test_delivery_unlocks_topic_for_the_witness_in_the_coastal_world(self):
        with TemporaryDirectory() as data:
            game = Session(WORLDS / "lighthouse", data)
            game.provider = Model()
            topic = "share.keeper.tide_gauge"
            game.perform("travel.village")
            game.perform("accept_delivery")
            game.perform("travel.lighthouse")
            self.assertNotIn(topic, {action["id"] for action in game.view()["actions"]})
            before = deepcopy(game.engine.state["owners"])
            game.perform("deliver_medicine")
            self.assertNotEqual(game.engine.state["owners"], before)
            self.assertIn(topic, {action["id"] for action in game.view()["actions"]})
            self.assertTrue(any("旧潮尺" in line["text"] for line in game.perform(topic)))

    def test_missed_plan_uses_world_travel_time_and_resumes_mid_trip(self):
        with TemporaryDirectory() as data:
            game = Session(WORLDS / "star_academy", data)
            game.provider = Model()
            game.perform("travel.court")
            game.perform("ask_nora")
            game.perform("travel.dorm")
            game.perform("wait_evening")
            game.finish_sleep(game.prepare_sleep())
            game = Session.open_save(game.session_dir)
            game.perform("wait")
            game.perform("wait")
            self.assertEqual(game.view()["clock"]["label"], "10:00")
            game = Session.open_save(game.session_dir)
            self.assertFalse(game.engine.condition({"op": "at", "entity": "tutor", "location": "court"}))
            self.assertFalse(game.engine.condition({"op": "at", "entity": "tutor", "location": "archive"}))
            game.perform("travel.court")
            self.assertEqual(game.view()["clock"]["label"], "10:15")
            self.assertTrue(game.engine.condition({"op": "at", "entity": "tutor", "location": "archive"}))
