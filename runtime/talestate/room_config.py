"""Shared world-package rules for the optional multiplayer configuration."""

ROOM_DEFAULTS = {"enabled": False, "min_players": 2, "max_players": 4,
                 "roam_mode": "party_together", "time_sync": "vote_advance"}


def multiplayer_issues(world):
    if "multiplayer" not in world:
        return []
    value = world["multiplayer"]
    errors = []

    def error(field, message):
        errors.append({"severity": "ERROR", "code": "INVALID_MULTIPLAYER",
                       "path": "/multiplayer" + field, "message": message})

    if not isinstance(value, dict):
        error("", "联机配置需要对象。")
        return errors
    config = {**ROOM_DEFAULTS, **value}
    if type(config["enabled"]) is not bool:
        error("/enabled", "enabled 需要布尔值。")
    low, high = config["min_players"], config["max_players"]
    if type(low) is not int or type(high) is not int or not 1 <= low <= high <= 4:
        error("/max_players", "人数须满足 1 <= min_players <= max_players <= 4。")
    if config["roam_mode"] not in ("party_together", "free_roam"):
        error("/roam_mode", "roam_mode 可选 party_together 或 free_roam。")
    if config["time_sync"] not in ("vote_advance", "action_budget"):
        error("/time_sync", "time_sync 可选 vote_advance 或 action_budget。")
    return errors
