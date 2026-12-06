"""Load author-owned world definitions; keep content out of UI code."""

import hashlib
import json
from unicodedata import name as unicode_name
from .story import alternatives, valid_match
from .quest_feedback import REACTIONS, timing_issues
from .room_config import multiplayer_issues
from pathlib import Path


def validate_world(world):
    errors = []

    def error(path, message):
        errors.append({"code": "INVALID_DATA", "path": path, "message": message})

    if not isinstance(world, dict) or world.get("format") != "world-definition/v1":
        error("/format", "需要 world-definition/v1 世界定义")
        return errors
    if not world.get("world_id") or not isinstance(world.get("revision"), int):
        error("/world_id", "世界需要稳定 ID 和整数 revision")
    errors.extend(multiplayer_issues(world))
    tables = {}
    for section in ("locations", "entities", "items", "actions", "quests", "spells"):
        rows = world.get(section, [])
        if not isinstance(rows, list):
            error("/" + section, "需要列表")
            rows = []
        tables[section] = {}
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or not row.get("id"):
                error(f"/{section}/{index}", "需要 ID")
            elif row["id"] in tables[section]:
                error(f"/{section}/{index}/id", "同类内容 ID 重复")
            else:
                tables[section][row["id"]] = row
    if len([e for e in tables["entities"].values() if e.get("kind") == "player"]) != 1:
        error("/entities", "首版世界需要一个玩家实体")
    if "npc_naming" in world:
        validate_npc_names(world["npc_naming"], tables["entities"], error)
    scenario = world.get("scenario", {})
    setup = scenario.get("character_creation", {}) if isinstance(scenario, dict) else {}
    professions = setup.get("professions", []) if isinstance(setup, dict) else []
    tables["professions"] = {row["id"]: row for row in professions
                             if isinstance(row, dict) and isinstance(row.get("id"), str)} if isinstance(professions, list) else {}
    for entity in tables["entities"].values():
        if entity.get("location") not in tables["locations"]:
            error("/entities/" + entity["id"], "实体所在地点不存在")
        topics = entity.get("trusted_topics", [])
        if not isinstance(topics, list) or (topics and entity.get("kind") != "npc"):
            error("/entities/" + entity["id"] + "/trusted_topics", "只有 NPC 可以设置私下分享的话题列表")
        elif topics:
            validate_trusted_topics(entity["id"], topics, tables, error)
        if "quest_reaction" in entity and (
            entity.get("kind") != "npc" or entity["quest_reaction"] not in tuple(REACTIONS)
        ):
            error("/entities/" + entity["id"] + "/quest_reaction", "NPC 反应可选 strict、balanced 或 patient")
        shop = entity.get("shop")
        if shop:
            for key, price in shop.get("prices", {}).items():
                if key not in tables["items"] or type(price) is not int or price <= 0:
                    error("/entities/" + entity["id"] + "/shop", "货物需引用已有物品，价格需为正整数金币")
        for key, price in entity.get("lessons", {}).items():
            if key not in tables["spells"] or type(price) is not int or price < 0:
                error("/entities/" + entity["id"] + "/lessons", "课程需引用已有法术，学费需为非负整数")
    for item in tables["items"].values():
        if "slot" in item and item["slot"] not in ("weapon", "offhand", "body"):
            error("/items/" + item["id"], "装备槽需为weapon/offhand/body")
        if any(key not in ("attack", "defense", "magic_attack") or type(value) is not int or value < 0
               for key, value in item.get("bonuses", {}).items()):
            error("/items/" + item["id"], "装备加成为非负整数attack/defense/magic_attack")
        consumable = item.get("consumable")
        if consumable and (consumable.get("resource") not in ("health", "mana") or
                           type(consumable.get("amount")) is not int or consumable["amount"] <= 0):
            error("/items/" + item["id"], "药水需指定health/mana与正整数回复量")
        if type(item.get("barter_value", 0)) is not int or item.get("barter_value", 0) < 0:
            error("/items/" + item["id"], "抵价需为非负整数金币")
    for item in tables["items"].values():
        if "owner" not in item or (item["owner"] is not None and item["owner"] not in tables["entities"]):
            error("/items/" + item["id"], "物品所有者不存在")
    for action in tables["actions"].values():
        path = "/actions/" + action["id"]
        if action.get("actor") not in tables["entities"]:
            error(path, "动作执行者不存在")
        if not isinstance(action.get("duration_minutes", 0), int) or action.get("duration_minutes", 0) < 0:
            error(path, "动作耗时需要非负整数")
        preconditions = action.get("preconditions", [])
        for index, condition in enumerate(preconditions):
            if "blocked_hint" in condition and (
                not isinstance(condition["blocked_hint"], str) or not condition["blocked_hint"].strip()
                or action.get("ai_interaction") or tables["entities"].get(action.get("actor"), {}).get("kind") != "player"
                or not any(rule.get("op") == "at" and rule.get("entity") == action.get("actor")
                           and "blocked_hint" not in rule for rule in preconditions)
            ):
                error(f"{path}/preconditions/{index}/blocked_hint", "阻碍说明需要公开文本，仅用于有地点条件的玩家场景行动")
            _check_operation(condition, tables, path, error, condition=True)
        for effect in action.get("effects", []):
            _check_operation(effect, tables, path, error)
            if effect.get("op") == "issue_item":
                item, npc = effect.get("item"), effect.get("npc")
                if (tables["items"].get(item, {}).get("owner", False) is not None
                        or action.get("target") != npc
                        or [e.get("npc") for e in action["effects"] if e.get("op") == "npc_decision"] != [npc]
                        or not any(p.get("op") == "item_unissued" and p.get("item") == item
                                   for p in action.get("preconditions", []))
                        or tables["entities"].get(action.get("actor"), {}).get("kind") != "player"):
                    error(path, "签发需使用尚未制作的物品，且须由同一动作的目标 NPC 同意")
            if effect.get("op") == "npc_decision" and (
                    not action.get("ai_interaction") or action.get("target") != effect.get("npc")
                    or tables["entities"].get(effect.get("npc"), {}).get("kind") != "npc"
                    or not isinstance(effect.get("decision"), str) or not effect["decision"]):
                error(path, "人物决定需要该 NPC 本人确认，并提供决定 ID")
            if effect.get("op") == "investigate" and (
                    effect.get("entity") not in tables["entities"] or effect.get("location") not in tables["locations"]
                    or not isinstance(effect.get("clue"), str) or not effect["clue"]):
                error(path, "调查需要有效调查者、地点和线索 ID")
    for quest in tables["quests"].values():
        path = "/quests/" + quest["id"]
        for field, message in timing_issues(quest):
            error(f"{path}/{field}", message)
        if "quality_when" in quest:
            quality = alternatives(quest["quality_when"])
            if not quality or any(not valid_match(rule) or
                                  (rule.get("action") is not None and rule["action"] not in tables["actions"])
                                  for rule in quality):
                error(path + "/quality_when", "需要有效的质量证据规则")
        if quest.get("initial_status", "active") not in ("available", "active", "completed"):
            error("/quests/" + quest["id"], "任务初始状态需要 available、active 或 completed")
        rules = alternatives(quest.get("complete_when"))
        if not rules or any(not valid_match(rule) for rule in rules):
            error("/quests/" + quest["id"], "任务需要有效的事件证据")
        for match in rules:
            if valid_match(match) and match.get("action") and match["action"] not in tables["actions"]:
                error("/quests/" + quest["id"], "任务引用的动作不存在")
            if valid_match(match) and match["type"] == "trusted_information_shared":
                validate_topic_reference(match, tables, path, error)
        for effect in quest.get("rewards", []):
            _check_operation(effect, tables, "/quests/" + quest["id"], error)
            if effect.get("op") == "issue_item":
                error("/quests/" + quest["id"], "物品签发只能用于需要 NPC 同意的动作")
    map_data = world.get("map")
    if map_data:
        validate_transport(map_data, tables, error)
        size = map_data.get("size_km", {})
        if any(not isinstance(size.get(key), (int, float)) or size[key] <= 0 for key in ("width", "height")):
            error("/map/size_km", "地图宽高需要正数公里")
        if not isinstance(map_data.get("walking_speed_kmh", 4), (int, float)) or map_data.get("walking_speed_kmh", 4) <= 0:
            error("/map/walking_speed_kmh", "步行速度需要正数")
        edges = set()
        for index, route in enumerate(map_data.get("routes", [])):
            route_path = f"/map/routes/{index}"
            for rule in route.get("conditions", []):
                _check_operation(rule, tables, route_path + "/conditions", error, condition=True)
            valid_endpoints = True
            for endpoint in ("from", "to"):
                value = route.get(endpoint)
                if not isinstance(value, str) or value not in tables["locations"]:
                    valid_endpoints = False
                    error(route_path + "/" + endpoint, "道路端点必须是已有地点")
            if valid_endpoints:
                edge = frozenset((route["from"], route["to"]))
                if len(edge) != 2 or edge in edges:
                    error(route_path, "道路已经双向通行，请移除重复道路或连接自身的道路")
                edges.add(edge)
            if type(route.get("distance_km")) not in (int, float) or route["distance_km"] <= 0:
                error(route_path + "/distance_km", "道路距离需要正数公里")
    if not isinstance(scenario, dict):
        error("/scenario", "剧本配置需要对象")
    elif scenario.get("begin_action") and scenario["begin_action"] not in tables["actions"]:
        error("/scenario/begin_action", "开场行动需要引用已声明的动作")
    elif "character_creation" in scenario:
        path = "/scenario/character_creation"
        if not scenario.get("begin_action"):
            error("/scenario/begin_action", "角色创建需要开场行动")
        if not isinstance(professions, list) or not professions:
            error(path + "/professions", "角色创建需要可选专业列表")
        else:
            ids = set()
            for index, entry in enumerate(professions):
                field = f"{path}/professions/{index}"
                if not isinstance(entry, dict):
                    error(field, "专业需要对象")
                    continue
                key, label = entry.get("id"), entry.get("label")
                if not isinstance(key, str) or not key or key in ids:
                    error(field + "/id", "专业需要唯一 ID")
                else:
                    ids.add(key)
                if not isinstance(label, str) or not 1 <= len(label.strip()) <= 24:
                    error(field + "/label", "专业名称需要 1 到 24 个字符")
                if any(not isinstance(entry.get(key, ""), str) for key in ("opening", "unit")) or type(entry.get("custom", False)) is not bool:
                    error(field, "专业开场和所属部门需要文本，自定义标记需要布尔值")
            known_by = setup.get("known_by", [])
            if not isinstance(known_by, list) or any(not isinstance(key, str) or
                    tables["entities"].get(key, {}).get("kind") != "npc" for key in known_by):
                error(path + "/known_by", "已知玩家身份的人物需要引用已有 NPC")
    if isinstance(scenario, dict) and "prologue" in scenario:
        validate_prologue(scenario, tables, error)
    if isinstance(scenario, dict) and "character_stats" in scenario:
        starting_attributes = next((entity.get("attributes", {}) for entity in tables["entities"].values()
                                    if entity.get("kind") == "player"), {})
        validate_character_stats(scenario["character_stats"], tables["professions"], starting_attributes, error)
    clock = world.get("clock")
    if clock:
        if clock.get("home") not in tables["locations"] or not map_data:
            error("/clock/home", "昼夜机制需要地图和有效的家地点")
        if not (0 <= clock.get("start_minute", 480) < clock.get("night_minute", 1200) < 1440):
            error("/clock", "开始时间与入夜时间需要是当天依次递增的分钟数")
        if "afternoon_minute" in clock and (type(clock["afternoon_minute"]) is not int or not
                clock.get("start_minute", 480) < clock["afternoon_minute"] < clock.get("night_minute", 1200)):
            error("/clock/afternoon_minute", "午后时刻必须在开场与入夜之间")
    visit_ids = set()
    for row in world.get("night_opportunities", []):
        key = row.get("id")
        if (not clock or not key or key in visit_ids or row.get("location") not in tables["locations"]
                or tables["entities"].get(row.get("npc"), {}).get("kind") != "npc"
                or not row.get("title") or type(row.get("minutes")) is not int or row["minutes"] <= 0):
            error("/night_opportunities", "约见需要唯一 ID、有效人物、地点和时长")
        visit_ids.add(key)
        if row.get("period", "morning") not in ("morning", "afternoon") or type(row.get("scheduled", False)) is not bool:
            error("/night_opportunities", "约见时段须为 morning 或 afternoon，scheduled 须为布尔值")
        if "on_missed" in row:
            plan = row["on_missed"]
            if (not isinstance(plan, dict) or not isinstance(plan.get("location"), str)
                    or plan["location"] not in tables["locations"] or plan["location"] == row.get("location")
                    or type(plan.get("minutes")) is not int or plan["minutes"] <= 0
                    or not isinstance(plan.get("activity"), str) or not plan["activity"].strip()):
                error(f"/night_opportunities/{key}/on_missed", "失约后的行程需要另一个已有地点、正整数停留分钟数和当前活动")
        for rule in row.get("preconditions", []):
            _check_operation(rule, tables, "/night_opportunities", error, condition=True)
    for spell in tables["spells"].values():
        if spell.get("element") not in ("fire", "water", "ice", "lightning") or any(
                type(spell.get(key)) is not int or spell[key] <= 0 for key in ("mana_cost", "power")):
            error("/spells/" + spell["id"], "法术需要四系元素及正整数mana_cost/power")
    seen = set()
    for row in world.get("encounters", []):
        key = row.get("id")
        if not key or key in seen or row.get("location") not in tables["locations"]:
            error("/encounters", "怪物需要唯一ID和有效地点")
        seen.add(key)
        if row.get("element") not in (None, "fire", "water", "ice", "lightning"):
            error("/encounters", "怪物元素需为fire/water/ice/lightning")
        if type(row.get("health")) is not int or row["health"] <= 0 or any(
                type(row.get(field)) is not int or row[field] < 0 for field in ("attack", "defense")):
            error("/encounters", "怪物血量需为正整数，攻防需为非负整数")
        if type(row.get("reward_coins", 0)) is not int or row.get("reward_coins", 0) < 0:
            error("/encounters", "怪物金币奖励需为非负整数")
    return errors


def validate_topic_reference(match, tables, path, error):
    npc = tables["entities"].get(match["npc"], {})
    topics = npc.get("trusted_topics", [])
    if not isinstance(topics, list) or not any(isinstance(row, dict) and row.get("id") == match["topic"] for row in topics):
        error(path, "分享线索证据需要引用该 NPC 已定义的话题")


def validate_trusted_topics(npc_id, topics, tables, error):
    path = f"/entities/{npc_id}/trusted_topics"
    seen = set()
    for row in topics:
        if (not isinstance(row, dict) or not all(isinstance(row.get(key), str) and row[key].strip()
                                                for key in ("id", "title", "information"))
                or row["id"] in seen or "." in row["id"]
                or type(row.get("minimum_trust")) is not int or not 1 <= row["minimum_trust"] <= 100):
            error(path, "话题需要唯一 ID、标题、线索及 1 到 100 之间的最低信任")
            continue
        seen.add(row["id"])
        rules = row.get("preconditions", [])
        if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
            error(path, "话题的前置条件须为条件列表")
            continue
        for rule in rules:
            _check_operation(rule, tables, path, error, condition=True)


def validate_npc_names(policy, entities, error):
    path = "/npc_naming"
    if not isinstance(policy, dict):
        error(path, "命名规则需要是对象。")
        return
    fixed, blocked = policy.get("fixed_names", {}), policy.get("forbidden_names", [])
    allowed = policy.get("allowed_names")
    script = policy.get("script", "any")
    if (not isinstance(policy.get("style", ""), str) or script not in ("any", "han", "latin")
            or not isinstance(fixed, dict) or not isinstance(blocked, list)
            or not all(isinstance(value, str) and value.strip() for value in [*fixed.values(), *blocked])):
        error(path, "需要命名说明、有效文字体系、固定名称表和禁用名称列表。")
        return
    if "allowed_names" in policy and (not isinstance(allowed, list) or not allowed
            or not all(isinstance(value, str) and value.strip() for value in allowed)):
        error(path + "/allowed_names", "候选名称须为非空的名称列表。")
        return
    npcs = {key: entity for key, entity in entities.items() if entity.get("kind") == "npc"}
    for key in fixed.keys() - npcs.keys():
        error(path + "/fixed_names/" + key, "指定名称对应的 NPC 缺失。")
    seen = set()
    blocked = {word.strip().casefold() for word in blocked}
    candidates = set(allowed or [])
    for key, npc in npcs.items():
        label = npc.get("name")
        field = "/entities/" + key + "/name"
        if not isinstance(label, str) or not label.strip():
            error(field, "NPC 需要名称。")
            continue
        normalized = label.strip().casefold()
        if normalized in seen or normalized in blocked:
            error(field, "NPC 名称重复或出现在禁用名单中。")
        if key in fixed and label != fixed[key]:
            error(field, f"作者指定的名称为「{fixed[key]}」。")
        elif key not in fixed and candidates and label not in candidates:
            error(field, f"「{label}」不在本世界允许的 NPC 候选姓名中。")
        letters = [unicode_name(char, "") for char in label if char.isalpha()]
        prefix = {"han": "CJK ", "latin": "LATIN "}.get(script)
        if prefix and (not letters or any(not letter.startswith(prefix) for letter in letters)):
            error(field, f"名称不符合指定的文字体系 {script}。")
        seen.add(normalized)


def validate_character_stats(rows, professions, starting_attributes, error):
    path = "/scenario/character_stats"
    if not isinstance(rows, list):
        error(path, "角色属性需要列表")
        return
    by_id = {}
    for index, row in enumerate(rows):
        field = f"{path}/{index}"
        if not isinstance(row, dict):
            error(field, "属性需要对象")
            continue
        stat_id = row.get("id")
        if not isinstance(stat_id, str) or not stat_id or stat_id in by_id:
            error(field + "/id", "属性需要唯一 ID")
            continue
        by_id[stat_id] = row
        if not isinstance(row.get("label"), str) or not row["label"].strip():
            error(field + "/label", "属性需要名称")
        if not isinstance(row.get("description", ""), str):
            error(field + "/description", "属性说明需要文本")
        if type(row.get("editable", False)) is not bool:
            error(field + "/editable", "属性可编辑标记需要布尔值")
        invalid = [key for key in ("min", "max", "default")
                   if type(row.get(key)) is not int or not 0 <= row[key] <= 99999]
        for key in invalid:
            error(f"{field}/{key}", "属性数值需要 0 到 99999 的整数")
        if invalid:
            continue
        if row["min"] > row["max"]:
            error(field, "属性最小值不能超过最大值")
            continue
        if not row["min"] <= row["default"] <= row["max"]:
            error(field + "/default", "属性默认值需要在已声明的范围内")
        if stat_id in starting_attributes:
            value = starting_attributes[stat_id]
            if type(value) is not int or not row["min"] <= value <= row["max"]:
                error(field, "世界包填写的初始值超出该属性范围")
    for profession, entry in professions.items():
        values = entry.get("stats", {})
        field = "/scenario/character_creation/professions/" + profession + "/stats"
        if not isinstance(values, dict):
            error(field, "职业建议值需要对象")
            continue
        for key, value in values.items():
            if key not in by_id:
                error(field, "职业建议值需要引用有效属性")
                continue
            stat = by_id[key]
            lower, upper = stat.get("min"), stat.get("max")
            if type(lower) is int and type(upper) is int and lower <= upper:
                if type(value) is not int or not lower <= value <= upper:
                    error(field + "/" + key, "职业建议值需要在属性范围内")


def validate_transport(data, tables, error):
    modes = data.get("travel_modes", {})
    if not isinstance(modes, dict) or "walk" in modes:
        error("/map/travel_modes", "额外交通方式需要使用新 ID")
        return
    for key, row in modes.items():
        if (not key or "." in key or not isinstance(row, dict)
                or not isinstance(row.get("label"), str) or not row["label"].strip()
                or type(row.get("vehicle", False)) is not bool):
            error("/map/travel_modes/" + key, "交通方式需要名称及有效车辆设置")
    if ("vehicle_start" in data or any(isinstance(row, dict) and row.get("vehicle") for row in modes.values())) and (
            data.get("vehicle_start") not in tables["locations"]):
        error("/map/vehicle_start", "车辆初始位置必须是已有地点")
    for index, route in enumerate(data.get("routes", [])):
        trips = route.get("modes", {})
        if not isinstance(trips, dict) or any(
                key not in modes or not isinstance(trip, dict)
                or type(trip.get("minutes")) is not int or trip["minutes"] <= 0
                or type(trip.get("cost", 0)) is not int or trip.get("cost", 0) < 0
                for key, trip in trips.items()):
            error(f"/map/routes/{index}/modes", "路段交通需指定有效方式、正整数分钟及非负费用")


def validate_prologue(scenario, tables, error):
    scenes = scenario["prologue"]
    if not isinstance(scenes, list) or not scenes:
        error("/scenario/prologue", "序章需要至少一幕")
        return
    seen = set()
    for index, scene in enumerate(scenes):
        path = f"/scenario/prologue/{index}"
        if not isinstance(scene, dict) or any(not isinstance(scene.get(key), str) or not scene[key].strip()
                                              for key in ("title", "text")):
            error(path, "每幕需要标题和剧情正文")
            continue
        choices = scene.get("actions")
        narrator = scene.get("narration_only", False)
        if type(narrator) is not bool:
            error(path + "/narration_only", "纯旁白标记需要布尔值")
            continue
        if narrator:
            if choices not in (None, []):
                error(path + "/actions", "纯旁白序章不能包含行动")
            continue
        if not isinstance(choices, list) or not 2 <= len(choices) <= 4:
            error(path + "/actions", "每幕需要 2 到 4 个行动选项")
            continue
        guaranteed = False
        for key in choices:
            action = tables["actions"].get(key) if isinstance(key, str) else None
            if (not action or key in seen or key == scenario.get("begin_action") or action.get("ai_interaction")
                    or action.get("risk_warning") or not action.get("effects")
                    or tables["entities"].get(action.get("actor"), {}).get("kind") != "player"
                    or action.get("intent") in ("sleep", "wait_period")):
                error(path + "/actions", "序章选项必须引用独立、可本地执行且有结果的玩家行动")
                continue
            seen.add(key)
            guaranteed |= not action.get("preconditions")
        if not guaranteed:
            error(path + "/actions", "每幕至少需要一个无需前置条件的选项")


def _check_operation(operation, tables, path, error, condition=False):
    op = operation.get("op")
    allowed = ({"at", "owned_by", "item_unissued", "quest_status", "profession", "attribute", "day", "evidence"} if condition
               else {"move", "transfer", "consume", "add_attribute", "activate_quest", "investigate", "npc_decision", "issue_item"})
    if op not in allowed:
        error(path, "不支持的规则：" + str(op))
        return
    if op == "evidence":
        match = operation.get("match")
        if not valid_match(match):
            error(path, "前置证据不完整")
        elif match["type"] == "trusted_information_shared":
            validate_topic_reference(match, tables, path, error)
    if op == "item_unissued" and operation.get("item") not in tables["items"]:
        error(path, "签发前置条件须引用物品")
    if op == "profession" and (not isinstance(operation.get("value"), str) or operation["value"] not in tables["professions"]):
        error(path, "专业条件需要引用角色创建中的专业 ID")
    references = {"entity": "entities", "location": "locations", "item": "items", "quest": "quests", "npc": "entities"}
    if not condition and op == "transfer":
        references.update({"from": "entities", "to": "entities"})
    for key, table in references.items():
        if key in operation and operation[key] not in tables[table]:
            error(path, f"{key} 引用不存在：{operation[key]}")


def content_hash(world):
    raw = json.dumps(world, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_world(path):
    path = Path(path)
    if path.is_dir():
        path /= "world.json"
    world = json.loads(path.read_text(encoding="utf-8-sig"))
    errors = validate_world(world)
    if errors:
        raise ValueError("；".join(e["path"] + ": " + e["message"] for e in errors))
    from .schedule import timing_diagnostics
    root = path.parent.resolve()
    schedules = {}
    for entity in world["entities"]:
        if entity["kind"] != "npc" or not entity.get("memory_file"):
            continue
        seed_path = (root / entity["memory_file"]).resolve()
        if seed_path.is_relative_to(root) and seed_path.is_file():
            seed = json.loads(seed_path.read_text(encoding="utf-8-sig"))
            if isinstance(seed, dict) and "schedule" in seed:
                schedules[entity["id"]] = seed["schedule"]
    errors = [row for row in timing_diagnostics(world, schedules.items()) if row["severity"] == "ERROR"]
    if errors:
        raise ValueError("；".join(e["path"] + ": " + e["message"] for e in errors))
    for entity in world["entities"]:
        if entity["id"] in schedules:
            entity.setdefault("schedule", schedules[entity["id"]])
    return world, path.parent
