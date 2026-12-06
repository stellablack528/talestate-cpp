"""Track committed turn changes for the authoring preview."""

from functools import wraps

from .memory import memory_index
from .narration import rejection_feedback


def tracked_turn(operation):
    @wraps(operation)
    def run(session, *args, **kwargs):
        if session._tracking_turn:
            return operation(session, *args, **kwargs)
        before = _state(session)
        session._tracking_turn = True
        session.action_rejection = None
        try:
            return operation(session, *args, **kwargs)
        except ValueError as exc:
            if rejection := getattr(exc, "rejection", None):
                session.action_rejection = {**rejection, "feedback": rejection_feedback(rejection)}
            raise
        finally:
            session.state_diff = _diff(before, _state(session))
            session._tracking_turn = False
    return run


def _state(session):
    engine = session.engine
    state = engine.state
    minute = state["minute"]
    start = engine.world.get("clock", {}).get("start_minute", 480)
    return {"minute": minute, "day": (start + minute) // 1440 + 1,
            "location": state["entities"][engine.player]["location"],
            "inventory": {item for item, owner in state["owners"].items() if owner == engine.player},
            "quests": dict(state["quests"]), "memory": memory_index(session.memory.records)}


def _diff(before, after):
    changed = {}
    for key in ("minute", "day", "location"):
        if before[key] != after[key]:
            changed[key] = {"before": before[key], "after": after[key]}
    added = sorted(after["inventory"] - before["inventory"])
    removed = sorted(before["inventory"] - after["inventory"])
    if added or removed:
        changed["inventory"] = {"added": added, "removed": removed}
    quests = {quest: {"before": before["quests"].get(quest), "after": status}
              for quest, status in after["quests"].items() if before["quests"].get(quest) != status}
    if quests:
        changed["quests"] = quests
    memory = {}
    for npc, records in after["memory"].items():
        counts = {}
        for kind, entries in records.items():
            old = before["memory"].get(npc, {}).get(kind, {})
            added = len(entries.keys() - old.keys())
            updated = sum(entries[key] != old[key] for key in entries.keys() & old.keys())
            if added or updated:
                counts[kind] = {"added": added, "updated": updated}
        if counts:
            memory[npc] = counts
    if memory:
        changed["npc_memory"] = memory
    return changed
