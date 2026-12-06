"""Author-owned daily windows and action time costs."""

from .story import valid_match


ACTION_COSTS = {
    "observe": (1, 3, 5),
    "talk": (5, 5, 10),
    "inquire": (20, 25, 30),
    "search": (60, 90, 120),
    "rest": (30, 60, 120),
}
INTENT_COSTS = {"observe": "observe", "talk": "talk", "inquire": "inquire",
                "investigate": "search", "search": "search", "rest": "rest", "wait": "rest"}
WINDOW_CLOSED = "对方现在无法接待。可以等开放后再来，或查看当前可做的行动。"


def active_slot(rules, minute, condition_met):
    matching = (row for row in rules if row["start_minute"] <= minute < row["end_minute"]
                and ("condition" not in row or condition_met(row["condition"])))
    return max(matching, default=None, key=lambda row: (row.get("priority", 0), "condition" in row))


def timing_diagnostics(world, seed_schedules=()):
    if not isinstance(world, dict):
        return []
    issues = []

    def issue(path, message, code="INVALID_SCHEDULE", severity="ERROR"):
        issues.append({"severity": severity, "code": code, "path": path, "message": message})

    sections = ("locations", "items", "entities", "quests")
    tables = {section: {row["id"]: row for row in world.get(section, []) if isinstance(row, dict)
                        and isinstance(row.get("id"), str)} for section in sections
              if isinstance(world.get(section, []), list)}
    clock = world.get("clock")
    if isinstance(clock, dict) and "action_costs" in clock:
        costs = clock["action_costs"]
        if not isinstance(costs, dict):
            issue("/clock/action_costs", "耗时配置需要对象。", "INVALID_TIME_COST")
        else:
            for category, row in costs.items():
                if (category not in ACTION_COSTS or not isinstance(row, dict)
                        or any(type(row.get(key)) is not int for key in ("min", "default", "max"))
                        or not 0 <= row["min"] <= row["default"] <= row["max"] <= 1440):
                    issue(f"/clock/action_costs/{category}", "需要已知类别及有序的整数 min/default/max（0 到 1440）。",
                          "INVALID_TIME_COST")

    entities = tables.get("entities", {})
    schedules = [(npc_id, f"/entities/{npc_id}/schedule", row["schedule"])
                 for npc_id, row in entities.items() if "schedule" in row]
    for npc_id, rules in seed_schedules:
        path = f"/npc_seeds/{npc_id}/schedule"
        if npc_id in entities and "schedule" in entities[npc_id]:
            if entities[npc_id]["schedule"] != rules:
                issue(path, "同一 NPC 的人物定义和初始文件包含不同的日程。")
        else:
            schedules.append((npc_id, path, rules))
    for npc_id, path, rules in schedules:
        if entities.get(npc_id, {}).get("kind") != "npc" or not isinstance(rules, list):
            issue(path, "日程需要声明在 NPC 上，并使用列表。")
            continue
        windows = {}
        for index, row in enumerate(rules):
            field = f"{path}/{index}"
            if not isinstance(row, dict):
                issue(field, "每条日程需要对象。")
                continue
            start, end, location = row.get("start_minute"), row.get("end_minute"), row.get("location_id")
            valid_time = type(start) is int and type(end) is int and 0 <= start < end <= 1440
            if not valid_time:
                issue(field, "日程须满足 0 <= start_minute < end_minute <= 1440。")
            if ("location_id" not in row or location is not None
                    and (not isinstance(location, str) or location not in tables.get("locations", {}))):
                issue(field + "/location_id", "地点必须是已声明的地点或 null。", "UNKNOWN_REFERENCE")
            priority = row.get("priority", 0)
            if type(priority) is not int:
                issue(field + "/priority", "优先级需要整数。")
            if "available" in row and type(row["available"]) is not bool:
                issue(field + "/available", "available 需要布尔值。")
            for key in ("activity", "unavailable_reason"):
                if key in row and not isinstance(row[key], str):
                    issue(f"{field}/{key}", f"{key} 需要文本。")
            if "condition" in row:
                if not _valid_condition(row["condition"], tables, world):
                    issue(field + "/condition", "日程条件需要引擎支持的规则和已声明的引用。")
            elif valid_time and type(priority) is int:
                other = next((old for old in windows.get(priority, ())
                              if start < old[1] and old[0] < end), None)
                if other:
                    issue(field, f"与同优先级的无条件日程 #{other[2] + 1} 重叠，重叠时先声明的规则生效。",
                          "OVERLAPPING_SCHEDULE", "WARNING")
                windows.setdefault(priority, []).append((start, end, index))
    return issues


def _valid_condition(rule, tables, world):
    if not isinstance(rule, dict):
        return False

    def reference(field, section):
        value = rule.get(field)
        return isinstance(value, str) and value in tables.get(section, {})

    op, value = rule.get("op"), rule.get("value")
    if op == "at":
        return reference("entity", "entities") and reference("location", "locations")
    if op == "owned_by":
        return reference("entity", "entities") and reference("item", "items")
    if op == "item_unissued":
        return reference("item", "items")
    if op == "quest_status":
        return reference("quest", "quests") and value in ("available", "active", "completed", "failed", "expired")
    if op == "attribute":
        return (reference("entity", "entities") and isinstance(rule.get("attribute"), str)
                and rule.get("compare", "eq") in ("eq", "gte", "lte") and type(value) is int)
    if op == "day":
        return type(value) is int and value > 0
    if op == "evidence":
        return valid_match(rule.get("match"))
    if op == "profession":
        setup = world.get("scenario") or {}
        creation = setup.get("character_creation", {}) if isinstance(setup, dict) else {}
        return isinstance(creation, dict) and isinstance(value, str) and any(
            isinstance(row, dict) and row.get("id") == value for row in creation.get("professions", []))
    return False
