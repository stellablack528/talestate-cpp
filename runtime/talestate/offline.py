"""Resolve explicit local inputs and render NPC feedback from committed events."""

import re

from .engine import ActionError
from .narration import render_event
from .perspective import role_context


def gift_intent(engine, text, selected_npc):
    named = re.fullmatch(r"(?:我)?把(.+?)(?:送给|赠给)(.+)", text)
    direct = re.fullmatch(r"(?:我)?(?:送你|给你)(.+)", text) if selected_npc else None
    if not named and not direct:
        return None
    if named:
        item_name, npc_name = (part.strip() for part in named.groups())
        targets = [npc for npc in engine.present_npcs(include_unavailable=True) if npc_name in (engine.name(npc), npc)]
        if len(targets) != 1 or (selected_npc and selected_npc != targets[0]):
            raise ActionError("请指明当前在场的收礼人。", code="NPC_TARGET_REQUIRED")
        npc_id = targets[0]
    else:
        npc_id, item_name = selected_npc, direct[1].strip()
    items = [item for item, owner in engine.state["owners"].items()
             if owner == engine.player and item_name in (item, engine.name(item))]
    if len(items) != 1:
        raise ActionError("请写出背包中要送出的那件物品的完整名字。", code="OWNERSHIP_REQUIRED")
    return npc_id, {"give": items, "receive": [], "coins": 0}


def npc_reply(engine, memory, npc_id, events, text, action=None, *, gift=False, interaction_state=None):
    """Use the recipient's own context and this turn's witnessed results."""
    if gift:
        names = "、".join(engine.name(event["item"]) for event in events if event["type"] == "delivered")
        return f"谢谢，{names}我收下了。"
    context = role_context(engine, memory, npc_id, events, text, interaction_state=interaction_state)
    witnessed = context["witnessed_action"]
    if action:
        detail = next((event for event in witnessed
                       if event["type"] == "trusted_information_shared"), None)
        if detail:
            return detail["information"]
        accepted = next((event for event in witnessed if event["type"] == "quest_accepted"), None)
        transferred = next((event for event in witnessed if event["type"] == "delivered"), None)
        if transferred and transferred["to"] == npc_id:
            reply = f"{engine.name(transferred['item'])}我收到了，谢谢你跑这一趟。"
            if accepted:
                reply += engine.quests[accepted["quest"]]["title"] + "。"
            return reply
        if accepted:
            quest = engine.quests[accepted["quest"]]
            item = transferred["item"] if transferred and transferred["from"] == npc_id else None
            recipient = quest.get("recipient")
            if item and recipient and recipient != engine.player:
                return f"那就拜托你了。请把{engine.name(item)}交给{engine.name(recipient)}。"
            return "那就托你了，有消息再来告诉我。"
        if transferred:
            return f"来，{engine.name(transferred['item'])}给你。"
        return next((line for event in witnessed if (line := render_event(engine, event))), "好，我知道了。")
    if any(word in text for word in ("委托", "帮忙", "有什么事", "需要帮")):
        offered = [row for row in context["known_quests"] if row["known_status"] == "offered"]
        if offered:
            quest = offered[0]
            accept = next((row for row in engine.available_actions(include_locked=False) if row["target"] == npc_id and any(
                effect.get("op") == "activate_quest" and effect.get("quest") == quest["id"]
                for effect in row.get("effects", []))), None)
            return f"正有件事想托你帮忙。{quest['title']}。" + (
                f"愿意的话，你可以输入「{accept['name']}」。" if accept else "")
        return "我这里暂时没有新事要托你。"
    if text.rstrip("。！! ") in ("你好", "您好", "早上好", "下午好", "晚上好", "嗨"):
        return "你好。路上顺利吗？"
    activity = memory.records[npc_id].get("daily_state", {}).get("activity")
    return f"我手头正忙。{activity}" if activity else "我在听。要问这里的事，还是有东西要交给我？"
