"""A signed permit must enter the bag and reach the archivist before copying."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from talestate import Session
from talestate.engine import ActionError


WORLD = Path(__file__).resolve().parents[1] / "worlds" / "star_academy"
ITEM = "transcription_permit"
ISSUE = "issue_transcription_permit"
REGISTER = "register_transcription_permit"
COPY = "read_calibration_ledger"


class PermitModel:
    configured = True
    usage = {}

    def __init__(self):
        self.action = None
        self.accept = False
        self.role = {}

    def json_reply(self, instructions, context):
        if "actions" in context:
            if self.action:
                assert self.action in {action["id"] for action in context["actions"]}
            return {"action_id": self.action}
        if context.get("phase") == "nightly":
            return {"facts": []}
        if context.get("phase") == "night_director":
            return {"meetings": [], "visit": None}
        self.role = context
        return {"text": "好。", "activity": "整理手边的册页。",
                "decision_outcome": "accept" if self.accept else "reject"}


class AcademyPermit(unittest.TestCase):
    def test_dialogue_issues_and_registers_real_proof(self):
        with TemporaryDirectory() as data:
            game = Session(WORLD, data)
            model = game.provider = PermitModel()
            game.perform("travel.court")
            with self.assertRaises(ActionError):
                game.engine.execute(ISSUE)
            model.action = ISSUE
            game.take_turn("请你给我一份当场抄校准簿的证明。", npc_id="tutor")
            self.assertNotIn(ITEM, game.engine.state["owners"])
            self.assertTrue(model.role["proposed_decision"]["items_to_issue"])
            model.accept = True
            game.take_turn("原簿会留在档案室，请签个许可。", npc_id="tutor")
            self.assertEqual(game.engine.state["owners"][ITEM], "player")
            self.assertIn(ITEM, {item["id"] for item in game.view()["inventory"]})
            self.assertNotIn(ISSUE, {action["id"] for action in game.view()["actions"]})

            game = Session.open_save(game.session_dir)
            game.provider = model
            game.perform("travel.archive")
            self.assertNotIn(COPY, {action["id"] for action in game.view()["actions"]})
            model.action = None
            game.take_turn("我拿到许可了。", npc_id="archivist")
            self.assertFalse(any(event["type"] == "delivered" for event in model.role["witnessed_action"]))
            self.assertNotIn(COPY, {action["id"] for action in game.view()["actions"]})

            model.action = REGISTER
            game.take_turn("把艾琳给我的证明交给你登记。", npc_id="archivist")
            self.assertEqual(game.engine.state["owners"][ITEM], "archivist")
            self.assertTrue(any(event["type"] == "delivered" and event["item"] == ITEM
                                for event in model.role["witnessed_action"]))
            game.perform(COPY)
            self.assertEqual(game.engine.state["quests"]["read_the_ring"], "completed")
            self.assertEqual(game.engine.state["quests"]["align_the_tower"], "active")

    def test_guided_review_records_quality_feedback(self):
        with TemporaryDirectory() as data:
            game = Session(WORLD, data)
            model = game.provider = PermitModel()
            model.accept = True
            game.perform("travel.court")
            game.perform("ask_nora")
            game.perform("travel.dorm")
            game.perform("wait_evening")
            game.perform("sleep")
            game.perform("travel.court")
            results = game.perform("visit.tutor_morning_review")
            self.assertTrue(any("认可你有实据、办得扎实" in line["text"] for line in results))
            self.assertEqual(game.engine.state["entities"]["tutor"]["attributes"]["quest_trust"], 3)
            self.assertEqual(game.engine.state["quests"]["read_the_ring"], "completed")
            self.assertEqual(game.engine.state["quests"]["align_the_tower"], "active")

    def test_missed_review_moves_tutor_and_survives_reopen(self):
        with TemporaryDirectory() as data:
            game = Session(WORLD, data)
            model = game.provider = PermitModel()
            model.accept = True
            game.perform("travel.court")
            game.perform("ask_nora")
            game.perform("travel.dorm")
            game.perform("wait_evening")
            game = Session.open_save(game.session_dir)
            game.perform("sleep")
            self.assertEqual(game.engine.state["visits"]["tutor_morning_review"]["status"], "open")
            game.perform("wait")
            game.perform("wait")
            self.assertEqual(game.view()["clock"]["label"], "10:00")

            game = Session.open_save(game.session_dir)
            for location in ("court", "archive"):
                self.assertFalse(game.engine.condition({"op": "at", "entity": "tutor", "location": location}))
            game.perform("travel.court")
            self.assertEqual(game.view()["clock"]["label"], "10:15")
            self.assertNotIn("tutor", game.view()["present_npcs"])
            self.assertIn("离开约见地点", game.take_turn("观察四周")[-1]["text"])
            with self.assertRaisesRegex(ActionError, "不在场"):
                game.take_turn("您还在等我吗？", npc_id="tutor")
            game.perform("travel.archive")
            self.assertIn("tutor", game.view()["present_npcs"])
            change, = [event for event in game.engine.state["events"] if event["type"] == "npc_plan_changed"]
            self.assertIn(change, game.memory.records["tutor"]["observations"])
            self.assertNotIn(change, game.memory.records["archivist"]["observations"])
            self.assertTrue(any(event["event_id"] == change["source_event_id"] and event["type"] == "visit_missed"
                                for event in game.engine.state["events"]))
            game.provider = model
            game.take_turn("老师，您在查什么？", npc_id="tutor")
            self.assertEqual(model.role["scene"]["id"], "archive")
            self.assertIn("翻查旧观象课", model.role["npc"]["daily_state"]["activity"])
            for _ in range(3):
                game.perform("wait")
            game.perform("travel.court")
            game = Session.open_save(game.session_dir)
            self.assertIn("tutor", game.view()["present_npcs"])
            self.assertEqual(sum(event["type"] == "npc_plan_changed" for event in game.engine.state["events"]), 1)
