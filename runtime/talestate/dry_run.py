"""Deterministic replay of authored game actions for regression tests."""

import json
from pathlib import Path


def run_script(session, steps):
    """Run a list of steps or read it from a JSON file. An assertion names its failed step."""
    if session.provider.configured:
        raise ValueError("Dry run requires an unconfigured Session.")
    if isinstance(steps, (str, Path)):
        steps = json.loads(Path(steps).read_text(encoding="utf-8-sig"))
    if not isinstance(steps, list):
        raise ValueError("A replay script must be an array of steps.")

    for index, step in enumerate(steps, 1):
        try:
            _run_step(session, step)
        except (AssertionError, KeyError, TypeError, ValueError) as exc:
            raise AssertionError(f"Step {index} {step!r}: {exc}") from exc


def _run_step(session, step):
    kind = step["type"]
    if kind == "assert_state":
        _assert_state(session.engine, step)
        return
    if kind == "create_character":
        session.create_character(step["name"], step["profession_id"], step.get("custom_profession", ""),
                                 stat_inputs=step.get("stat_inputs"))
        return
    if kind == "move":
        action_id = f"travel.{step['location']}"
    elif kind == "sleep":
        action_id = "sleep"
    elif kind == "perform":
        action_id = step["action_id"]
    else:
        raise ValueError(f"Unknown step type {kind!r}.")

    engine = session.engine
    action = next((row for row in engine.available_actions() if row["id"] == action_id), None)
    if action is None:
        raise ValueError(f"Action {action_id!r} is unavailable.")
    if action["intent"] in ("sleep", "wait_period") or action_id == "wait_evening":
        session.finish_sleep(session.prepare_time_jump(action_id))
        return
    # Authored NPC approvals are explicit inputs to the test. The engine still checks
    # every prerequisite and applies the same effects as it would in a live session.
    npc_accepted = step.get("npc_accepted") is True
    if action.get("ai_interaction") and not npc_accepted:
        raise ValueError(f"Action {action_id!r} needs an explicit scripted NPC approval.")
    events = engine.execute(action_id, accept_npc_decision=npc_accepted,
                            risk_confirmed=step.get("risk_confirmed") is True)
    session._record(events, "")


def _assert_state(engine, step):
    state = engine.state
    actual = {
        "day": engine.clock()["day"],
        "location": state["entities"][engine.player]["location"],
        "inventory": sorted(item for item, owner in state["owners"].items() if owner == engine.player),
    }
    for field, value in actual.items():
        if field in step:
            expected = sorted(step[field]) if field == "inventory" else step[field]
            _expect(field, expected, value)
    for quest, status in step.get("quests", {}).items():
        _expect(f"quests.{quest}", status, state["quests"].get(quest))
    if "condition" in step:
        _expect("condition", step.get("condition_expected", True), engine.condition(step["condition"]))


def _expect(field, expected, actual):
    if actual != expected:
        raise AssertionError(f"{field}: expected {expected!r}, got {actual!r}")
