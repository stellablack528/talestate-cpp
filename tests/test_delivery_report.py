"""Replay delivery, verbal reports and proof against the same accepted errand."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from talestate import Session
from talestate.engine import ActionError
from talestate.perspective import role_context
from talestate.provider import ModelError


WORLDS = Path(__file__).resolve().parents[1] / "worlds"


class ReplayModel:
    configured = True
    usage = {}

    def __init__(self):
        self.plan = {}
        self.request = None
        self.fail = False
        self.roles = []

    def json_reply(self, instructions, context):
        if "actions" in context:
            action = self.plan.get("action_id")
            if action:
                assert action in {row["id"] for row in context["actions"]}
            return self.plan
        self.roles.append(deepcopy(context))
        if self.fail:
            raise ModelError("模型超时")
        if "上一回复重复提出" in instructions:
            return {"text": "上回托你的那件事，还顺利吗？"}
        update = next((row for row in context["delivery_updates"] if row["new_this_turn"]), None)
        if update and update["status"] == "confirmed_delivered":
            return {"text": "我认得这个签名。好，这件事结了。"}
        if update and update["status"] == "player_claimed_delivery":
            return {"text": "你说送到了？辛苦了，我记下了。"}
        return {"text": "好，我听明白了。", "new_errand": self.request}


class DeliveryReplay(unittest.TestCase):
    def test_same_world_progress_replays_delivery_claim_and_receipt_in_two_worlds(self):
        cases = (
            ("lighthouse", "village", "merchant", "lighthouse", "keeper", "baker", "货单"),
            ("star_academy", "court", "tutor", "archive", "archivist", "student", "修订纸样"),
        )
        for world, start, giver, stop, recipient, bystander, name in cases:
            with self.subTest(world=world), TemporaryDirectory() as directory:
                game = Session(WORLDS / world, directory)
                model = game.provider = ReplayModel()
                game.perform("travel." + start)
                request = {"kind": "letter", "name": name, "description": "请核对这份物件。",
                           "recipient": recipient, "title": "送交" + name, "return_receipt": True,
                           "closing": "交接已经落实。"}
                model.plan = {"accept_new_errand": True}
                model.request = request
                game.take_turn("我帮你把东西送给" + game.engine.name(recipient) + "，需要回执。", giver)
                model.request = None
                key, quest = next(iter(game.engine.state["generated_quests"].items()))
                item = quest["complete_when"]["item"]
                report = "report_delivery." + key
                baseline = game.snapshot()

                # A false report closes the conversation but neither delivers the item nor pays a reward.
                model.plan = {"action_id": report}
                with self.assertRaises(ActionError):
                    game.perform(report, npc_id=bystander)
                game.take_turn(f"{name}已经送到对方手里了。", giver)
                claim = model.roles[-1]["delivery_updates"]
                self.assertEqual(claim[0]["status"], "player_claimed_delivery")
                self.assertEqual(claim[0]["source"], "player_verbal")
                self.assertEqual(game.engine.state["quests"][key], "active")
                self.assertEqual(game.engine.state["owners"][item], game.engine.player)
                self.assertEqual(game.view()["player"]["attributes"]["honor"], 0)
                self.assertFalse(any(e["type"] == "delivery_reported"
                                     for e in game.memory.records[bystander]["observations"]))
                game = Session.open_save(game.session_dir)
                game.provider = model
                remembered = role_context(game.engine, game.memory, giver, [], name)["delivery_updates"]
                self.assertEqual(remembered[0], {**claim[0], "new_this_turn": False})
                self.assertEqual(game.engine.state["quests"][key], "active")
                with self.assertRaises(ActionError):
                    game.perform(report)

                # Replay from the accepted errand. Real delivery is known only to the recipient.
                game.restore(baseline)
                game.perform("travel." + stop)
                delivery = game.perform(key + ".deliver")
                self.assertFalse(any(quest["closing"] in row["text"] for row in delivery))
                self.assertEqual(game.engine.state["quests"][key], "completed")
                self.assertEqual(game.engine.state["owners"][item], recipient)
                self.assertEqual(game.view()["player"]["attributes"]["honor"], 1)
                self.assertTrue(any("可以回去告诉" in row["closing"] for row in game.view()["quests"] if row["id"] == key))
                receipt = "receipt." + key
                game.perform(receipt + ".accept")
                game.perform("travel." + start)
                game = Session.open_save(game.session_dir)
                game.provider = model
                unseen = role_context(game.engine, game.memory, giver, [], "")
                self.assertEqual(unseen["delivery_updates"], [])
                self.assertEqual(next(q["delivery_status"] for q in unseen["known_quests"] if q["id"] == key), "awaiting_report")
                self.assertFalse(any(e["type"] == "quest_completed" and e["quest"] == key
                                     for e in unseen["npc"]["observations"]))

                # Re-proposing the same item while waiting gets corrected without creating another errand.
                model.plan = {}
                model.request = {**request, "name": "「" + name + "」", "title": "新标题"}
                game.take_turn("还有什么能帮忙的？", giver)
                self.assertEqual(set(game.engine.state["generated_quests"]), {key, receipt})
                self.assertIn("还顺利吗", game.dialogues[giver][-1]["npc"])
                model.request = None

                # The report is transactional and the truthful claim is still only hearsay.
                model.plan = {"action_id": report}
                before = game.snapshot()
                model.fail = True
                with self.assertRaises(ModelError):
                    game.take_turn(f"{name}已经送到对方手里了。", giver)
                self.assertEqual(game.snapshot(), before)
                model.fail = False
                game.take_turn(f"{name}已经送到对方手里了。", giver)
                self.assertEqual(model.roles[-1]["delivery_updates"], claim)
                self.assertIn("辛苦了", game.dialogues[giver][-1]["npc"])
                self.assertEqual(game.view()["player"]["attributes"]["honor"], 1)
                self.assertFalse(any(opening.startswith(key + ":") for opening in game._task_opening_keys(giver)))

                # Returning the real receipt upgrades the claim once. A subsequent reload stays closed.
                model.plan = {"action_id": receipt + ".deliver"}
                game.take_turn("这是对方给的回执，交给你。", giver)
                self.assertEqual(model.roles[-1]["delivery_updates"][0]["status"], "confirmed_delivered")
                self.assertIn("认得这个签名", game.dialogues[giver][-1]["npc"])
                game = Session.open_save(game.session_dir)
                game.provider = model
                with self.assertRaises(ActionError):
                    game.perform(report)
                with self.assertRaises(ActionError):
                    game.perform(receipt + ".deliver")
                self.assertEqual(sum(e["type"] == "delivery_confirmed" for e in game.engine.state["events"]), 1)
                self.assertEqual(role_context(game.engine, game.memory, bystander, [], name)["delivery_updates"], [])
                self.assertEqual(role_context(game.engine, game.memory, giver, [], "早上好")["delivery_updates"], [])
                recalled = role_context(game.engine, game.memory, giver, [], "说起" + name)
                self.assertEqual(recalled["delivery_updates"][0]["status"], "confirmed_delivered")
                self.assertFalse(recalled["delivery_updates"][0]["new_this_turn"])

                old_save = game.snapshot()
                for rows in (old_save["state"]["events"], old_save["npc_memories"][giver]["observations"]):
                    rows[:] = [e for e in rows if e["type"] not in ("delivery_reported", "delivery_confirmed")]
                game.restore(old_save)
                self.assertEqual(role_context(game.engine, game.memory, giver, [], name)["delivery_updates"][0]["status"],
                                 "confirmed_delivered")
                with self.assertRaises(ActionError):
                    game.perform(report)

    def test_authored_delivery_keeps_its_reward_single_and_report_optional(self):
        with TemporaryDirectory() as directory:
            game = Session(WORLDS / "lighthouse", directory)
            game.provider = ReplayModel()
            game.perform("travel.village")
            game.perform("accept_delivery")
            game.perform("travel.lighthouse")
            game.perform("deliver_medicine")
            reward = game.view()["player"]["attributes"]["coins"]
            self.assertGreater(reward, 0)
            game.perform("travel.village")
            game.perform("report_delivery.deliver_medicine", player_input="阿黛拉，药包我交给奥多了。")
            self.assertEqual(game.view()["player"]["attributes"]["coins"], reward)
            self.assertEqual(game.engine.state["quests"]["deliver_medicine"], "completed")
