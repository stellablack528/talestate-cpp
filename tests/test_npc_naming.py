"""Author naming policy is preserved in generation and enforced at export."""

from io import BytesIO
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from talestate.content import load_world
from tools.world_builder.builder import BuilderError, MEDIEVAL_NAME_REFERENCE, compile, generate, preview


class NPCNaming(TestCase):
    def test_passes_naming_references_and_rejects_renamed_or_wrong_script_npcs(self):
        sample = preview()
        policy = {"style": "沿海村庄用中文称呼", "script": "han", "fixed_names": {"keeper": "奥多"},
                  "forbidden_names": ["王爷"]}
        response = {"choices": [{"message": {"content": json.dumps(sample)}}]}
        with patch("tools.world_builder.builder.urlopen", return_value=BytesIO(json.dumps(response).encode())) as api:
            draft = generate(sample["sources"], npc_naming=policy, naming_references=MEDIEVAL_NAME_REFERENCE)
        wire = json.loads(api.call_args.args[0].data)
        context = json.loads(wire["messages"][-1]["content"])
        self.assertEqual(context["npc_naming"], policy)
        self.assertIn("坎特伯雷故事集", context["naming_references"])
        compiled = compile(draft)
        self.assertEqual(compiled["definition"]["npc_naming"], policy)
        self.assertNotIn("naming_references", compiled["definition"])

        keeper = next(npc for npc in draft["definition"]["entities"] if npc["id"] == "keeper")
        for unsuitable in ("Jason", "王爷", "老陈"):
            with self.subTest(name=unsuitable):
                keeper["name"] = unsuitable
                with self.assertRaises(BuilderError):
                    compile(draft)

    def test_western_profiles_repair_names_and_preserve_references(self):
        cases = (
            ("西方中世纪港口，有老灯塔。", "western_medieval", ("Adela", "Lambert", "Eleanor", "Anselm", "Aline")),
            ("北美高中校园，玩家刚入学。", "western_modern", ("Grace", "Jack", "Claire", "Lucas", "Emma")),
        )
        for source, profile, names in cases:
            with self.subTest(profile=profile):
                sample = preview()
                repaired = json.dumps(sample, ensure_ascii=False)
                for old, new in zip(("阿黛拉", "奥多", "玛蒂尔达", "马丁", "伊莲娜"), names):
                    repaired = repaired.replace(old, new)
                bad = json.loads(repaired.replace(names[0], "林岚"))
                bad["definition"]["locations"][0]["name"] = "林岚书店"
                rows = sample["definition"]["entities"]
                index = next(i for i, row in enumerate(rows) if row["id"] == "villager")
                replacement = {"patch": [{"op": "replace", "path": f"/definition/entities/{index}/name", "value": names[0]}]}
                replies = [self.model_reply(json.dumps(bad)), self.model_reply(json.dumps(replacement))]
                with patch("tools.world_builder.builder.urlopen", side_effect=replies) as api:
                    draft = generate([{"id": "example", "text": source}])
                initial = json.loads(api.call_args_list[0].args[0].data)["messages"]
                policy = json.loads(initial[-1]["content"])["npc_naming"]
                self.assertEqual(policy["profile"], profile)
                self.assertNotIn("林岚", initial[0]["content"])
                repair = json.loads(api.call_args_list[1].args[0].data)["messages"][-1]["content"]
                self.assertIn("/entities/villager/name", repair)
                result = compile(draft)
                self.assertEqual(result["definition"]["locations"][0]["name"], "林岚书店")
                self.assertEqual(json.dumps(result, ensure_ascii=False).count("林岚"), 1)
                self.assertIn(names[0], result["npc_seeds"]["villager"]["profile"])
                self.assertEqual(result["definition"]["npc_naming"], policy)
                self.assertEqual(draft["generation"]["usage"]["total_tokens"], 16)
                villager = next(npc for npc in draft["definition"]["entities"] if npc["id"] == "villager")
                for rejected in ("Lin Lan", names[1]):
                    with self.subTest(rejected=rejected), self.assertRaises(BuilderError):
                        villager["name"] = rejected
                        compile(draft)

    def test_ambiguous_name_repair_leaves_the_original_and_authored_exceptions_are_respected(self):
        sample = preview()
        valid = json.dumps(sample, ensure_ascii=False)
        policy = {"profile": "western_modern", "allowed_names": ["Jack", "Grace", "Lucas", "Emma"],
                  "fixed_names": {"villager": "林岚"}}
        for old, new in zip(("阿黛拉", "奥多", "玛蒂尔达", "马丁", "伊莲娜"), ("林岚", "Jack", "Grace", "Lucas", "Emma")):
            valid = valid.replace(old, new)
        wire = self.model_reply(valid)
        with patch("tools.world_builder.builder.urlopen", return_value=wire) as api:
            draft = generate(sample["sources"], npc_naming=policy)
        self.assertEqual(api.call_count, 1)
        compile(draft)

        ambiguous = json.loads(valid.replace("Jack", "陈伯").replace("Lucas", "陈伯"))
        indices = {row["id"]: i for i, row in enumerate(ambiguous["definition"]["entities"])}
        patch_response = {"patch": [
            {"op": "replace", "path": f"/definition/entities/{indices['keeper']}/name", "value": "Jack"},
            {"op": "replace", "path": f"/definition/entities/{indices['merchant']}/name", "value": "Lucas"},
        ]}
        with patch("tools.world_builder.builder.urlopen", side_effect=[
                self.model_reply(json.dumps(ambiguous)), self.model_reply(json.dumps(patch_response))]) as api:
            with self.assertRaisesRegex(BuilderError, "/npc_seeds/keeper/profile") as caught:
                generate(sample["sources"], npc_naming=policy)
        self.assertIn("陈伯", caught.exception.draft["npc_seeds"]["keeper"]["profile"])
        self.assertEqual(api.call_count, 2)

    def test_chinese_world_source_does_not_select_western_pool(self):
        sample = preview()
        authored = json.dumps(sample, ensure_ascii=False).replace("阿黛拉", "林岚")
        with patch("tools.world_builder.builder.urlopen", return_value=self.model_reply(authored)) as api:
            draft = generate([{"id": "example", "text": "中世纪的中国，一座有旧钟楼的港城。"}])
        initial = json.loads(api.call_args.args[0].data)["messages"]
        self.assertIsNone(json.loads(initial[-1]["content"])["npc_naming"])
        self.assertNotIn("npc_naming", draft["definition"])
        self.assertIn("林岚", json.dumps(compile(draft), ensure_ascii=False))

    def test_bundled_lighthouse_uses_the_same_names_in_world_and_seeds(self):
        world, path = load_world(Path(__file__).resolve().parents[1] / "worlds" / "lighthouse")
        fixed = world["npc_naming"]["fixed_names"]
        for npc in (entity for entity in world["entities"] if entity["kind"] == "npc"):
            seed = json.loads((path / npc["memory_file"]).read_text(encoding="utf-8-sig"))
            self.assertEqual(npc["name"], fixed[npc["id"]])
            self.assertIn(npc["name"], seed["profile"])
            self.assertNotIn("林岚", json.dumps(seed, ensure_ascii=False))

    @staticmethod
    def model_reply(text):
        return BytesIO(json.dumps({"choices": [{"message": {"content": text}}],
                                   "usage": {"total_tokens": 8}}).encode("utf-8"))
