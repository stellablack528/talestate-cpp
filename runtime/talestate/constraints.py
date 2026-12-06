"""Deterministic world conditions and the boundary for proposed actions."""

from .story import matches


class UnavailableAction(ValueError):
    """A proposed action was absent from the current legal actions."""


def resolve_proposal(action_id, actions):
    if action_id is None:
        return None
    chosen = next((action for action in actions if action["id"] == action_id), None)
    if chosen is None:
        raise UnavailableAction("这项行动当前不可执行，进度未改变。")
    return chosen


def blocked_scene_actions(engine, available):
    """Expose only author-approved explanations for blocked actions at this scene."""
    location = engine.state["entities"][engine.player]["location"]
    allowed = {action["id"] for action in available}
    blocked = {}
    for action in engine.actions.values():
        rules = action.get("preconditions", [])
        if (action["id"] in allowed or action["actor"] != engine.player or action.get("ai_interaction")
                or action["id"] in engine.prologue_actions or not any(rule.get("blocked_hint") for rule in rules)
                or not any(rule["op"] == "at" and rule["entity"] == engine.player and rule["location"] == location
                           for rule in rules)):
            continue
        failed = [rule for rule in rules if not engine.condition(rule)]
        if failed and all(rule.get("blocked_hint") for rule in failed):
            blocked[action["id"]] = {"id": action["id"], "name": action["name"], "hint": failed[0]["blocked_hint"]}
    return blocked


def action_rejection(engine, action_id, available):
    hint = blocked_scene_actions(engine, available).get(action_id)
    if hint:
        return "PRECONDITION_FAILED", hint["hint"]
    action = engine.actions.get(action_id)
    if action and action["actor"] == engine.player and action_id not in engine.prologue_actions:
        if reason := engine.action_lock(action):
            return "NPC_WINDOW_CLOSED", reason
        if any(not engine.condition(rule) for rule in action.get("preconditions", [])):
            return "PRECONDITION_FAILED", "当前地点、物品归属或任务进度不满足行动条件。"
    if action_id.startswith("travel."):
        return "ROUTE_UNAVAILABLE", "当前没有能这样前往目的地的路线。请查看地图上的开放道路。"
    return "ACTION_UNAVAILABLE", "当前没有这个玩家行动。"


def condition_met(world, state, rule):
    op = rule["op"]
    if op == "at":
        entity = state["entities"][rule["entity"]]
        return entity["location"] == rule["location"] and not entity.get("in_transit")
    if op == "owned_by":
        return state["owners"].get(rule["item"]) == rule["entity"]
    if op == "item_unissued":
        return rule["item"] not in state["owners"]
    if op == "quest_status":
        return state["quests"][rule["quest"]] == rule["value"]
    if op == "profession":
        return state.get("player_character", {}).get("profession_id") == rule["value"]
    if op == "attribute":
        value = state["entities"][rule["entity"]]["attributes"].get(rule["attribute"], 0)
        target = rule["value"]
        return {"eq": value == target, "gte": value >= target, "lte": value <= target}[rule.get("compare", "eq")]
    if op == "day":
        day = (world.get("clock", {}).get("start_minute", 480) + state["minute"]) // 1440 + 1
        return day >= rule["value"]
    if op == "evidence":
        return any(matches(event, rule["match"]) for event in state["events"])
    return False
