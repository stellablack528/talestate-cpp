"""Build an allowlist of draft edits and apply a small JSON Patch subset."""
from __future__ import annotations

from copy import deepcopy
import json
import re


class PatchError(ValueError):
    pass


_MISSING = object()
_PROTECTED = {"id", "npc_id", "world_id", "revision", "format", "npc_naming", "source_ref", "unsupported"}


def remove_duplicate_routes(draft):
    """Drop duplicate bidirectional roads only when all their travel rules agree."""
    definition = draft["definition"]
    map_data = definition.get("map")
    routes = map_data.get("routes") if isinstance(map_data, dict) else None
    if not isinstance(routes, list):
        return 0
    kept, seen = [], set()
    for route in routes:
        if isinstance(route, dict):
            start, end = route.get("from"), route.get("to")
            if isinstance(start, str) and isinstance(end, str) and start != end:
                edge = frozenset((start, end))
                rules = json.dumps({key: val for key, val in route.items() if key not in ("from", "to")}, sort_keys=True)
                if (edge, rules) in seen:
                    continue
                seen.add((edge, rules))
        kept.append(route)
    map_data["routes"] = kept
    return len(routes) - len(kept)


def _pointer(parts):
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _resolve_path(draft, path):
    """Resolve an issue path, which may use an entity ID in place of a list index."""
    parts = path.strip("/").split("/")
    absolute = parts if parts[0] in ("npc_seeds", "requirements") else ["definition", *parts]
    node, resolved = draft, []
    for part in absolute:
        if isinstance(node, dict):
            node = node.get(part, _MISSING)
            resolved.append(part)
        elif isinstance(node, list):
            if part.isascii() and part.isdecimal():
                index = int(part)
            else:
                matches = [i for i, row in enumerate(node) if isinstance(row, dict) and row.get("id") == part]
                if len(matches) != 1:
                    return (), _MISSING
                index = matches[0]
            if index >= len(node):
                return (), _MISSING
            node = node[index]
            resolved.append(index)
        else:
            return (), _MISSING
    return tuple(resolved), node


def repair_targets(draft, issues):
    targets = {}
    for issue in issues:
        if issue["code"] == "UNCOVERED_REQUIREMENT" or issue["path"].count("/") < 2:
            continue
        parts, value = _resolve_path(draft, issue["path"])
        if len(parts) < 2 or any(part in _PROTECTED for part in parts):
            continue
        if parts[0] == "requirements" and parts[-1] != "implemented_by" and not (
            len(parts) == 4 and parts[-2] == "implemented_by"
        ):
            continue
        # Existing collections can contain good siblings. A diagnosed text slot
        # may hold a collection if it was generated with the wrong type.
        explicit_collection = parts[-1] in ("character_stats", "implemented_by", "initial_memories")
        seed_text = parts[0] == "npc_seeds" and (
            len(parts) == 3 and parts[-1] == "profile"
            or len(parts) == 5 and parts[2] == "initial_memories" and parts[-1] == "text"
        )
        if not seed_text and (isinstance(value, dict)
                              or isinstance(value, list) and (value or not explicit_collection)):
            continue
        if value is _MISSING and not isinstance(parts[-1], str):
            continue
        key = _pointer(parts)
        target = targets.setdefault(key, {"parts": parts, "op": "add" if value is _MISSING else "replace",
                                          "current": None if value is _MISSING else value, "issues": []})
        target["issues"].append(issue)
    return targets


def apply_draft_patch(draft, response, targets):
    operations = response.get("patch")
    if set(response) != {"patch"} or not isinstance(operations, list) or not 1 <= len(operations) <= len(targets):
        raise PatchError("修复响应需要一个非空 patch 数组。")
    seen = set()
    changed = False
    candidate = deepcopy(draft)
    for operation in operations:
        if (not isinstance(operation, dict) or set(operation) != {"op", "path", "value"}
                or not isinstance(operation["path"], str)):
            raise PatchError("补丁操作需要 op、path 和 value。")
        path = operation["path"]
        target = targets.get(path)
        if target is None or operation["op"] != target["op"] or path in seen:
            raise PatchError(f"补丁超出允许范围或重复修改：{path}")
        seen.add(path)
        node = candidate
        *parents, field = target["parts"]
        for part in parents:
            node = node[part]
        value = deepcopy(operation["value"])
        if target["op"] == "replace" and type(value) is type(node[field]) and value == node[field]:
            continue
        node[field] = value
        changed = True
    if not changed:
        raise PatchError("补丁没有改变任何字段。")
    return candidate


def repair_renamed_mentions(previous, candidate):
    """Propagate an unambiguous name correction without rewriting any sentences."""
    def names(draft):
        entities = draft["definition"].get("entities", [])
        return ({row["id"]: row.get("name") for row in entities
                 if isinstance(row, dict) and isinstance(row.get("id"), str)}
                if isinstance(entities, list) else {})

    old, new = names(previous), names(candidate)
    renames = {name: new[key] for key, name in old.items()
               if isinstance(name, str) and name.strip() and isinstance(new.get(key), str) and new[key] != name}
    if not renames:
        return []
    patterns = {name: re.compile(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])" if name.isascii() else re.escape(name),
                                 re.IGNORECASE) for name in renames}
    ordered = sorted(patterns, key=len, reverse=True)
    matcher = re.compile("|".join(f"({patterns[name].pattern})" for name in ordered), re.IGNORECASE)
    ambiguous = {name for name, pattern in patterns.items() if
                 sum(bool(pattern.search(other)) for other in old.values() if isinstance(other, str)) > 1}
    fields = {"title", "description", "profile", "voice", "author_notes", "text", "information"}
    issues = []

    def visit(node, path=(), field=""):
        if isinstance(node, dict):
            for key, value in node.items():
                if key != "npc_naming":
                    node[key] = visit(value, (*path, key), key)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                node[index] = visit(value, (*path, index), field)
        elif isinstance(node, str) and (field in fields or
                field == "name" and path[:2] in (("definition", "actions"), ("definition", "items"))):
            def replace(match):
                name = ordered[match.lastindex - 1]
                if name in ambiguous:
                    issues.append({"code": "AMBIGUOUS_NPC_NAME", "path": _pointer(path),
                                   "message": f"这里的「{name}」可能指多个人，需要创作者确认。"})
                    return match[0]
                return renames[name]
            node = matcher.sub(replace, node)
        return node

    for section in ("definition", "npc_seeds", "requirements"):
        visit(candidate[section], (section,))
    return issues
