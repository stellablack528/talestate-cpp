"""World-package checks that use authored data and local files only."""

from collections import deque
import json
from pathlib import Path


def check_map(world, locations, emit):
    clock = world.get("clock", {})
    if not isinstance(clock, dict):
        emit("/clock", "时钟配置必须是对象。")
        clock = {}
    if "map" not in world:
        return
    map_data = world["map"]
    if not isinstance(map_data, dict):
        emit("/map", "地图配置必须是对象。")
        return
    routes = map_data.get("routes", [])
    if not isinstance(routes, list):
        emit("/map/routes", "道路必须以列表声明。")
        return
    neighbors = {key: set() for key in locations}
    edges = []
    for index, route in enumerate(routes):
        path = f"/map/routes/{index}"
        if not isinstance(route, dict):
            emit(path, "道路必须声明两个已有地点。", "INVALID_ROUTE")
            continue
        start, end = route.get("from"), route.get("to")
        for name, endpoint in (("from", start), ("to", end)):
            if not isinstance(endpoint, str) or endpoint not in locations:
                emit(f"{path}/{name}", f"道路端点不存在：{endpoint!r}。", "UNKNOWN_REFERENCE")
        if not all(isinstance(key, str) and key in locations for key in (start, end)):
            continue
        if start == end or end in neighbors[start]:
            emit(path, "道路不能连接自身或重复声明双向道路。", "INVALID_ROUTE")
            continue
        neighbors[start].add(end)
        neighbors[end].add(start)
        edges.append((path, start, end))
        distance = route.get("distance_km")
        if type(distance) not in (int, float) or not 0 < distance < float("inf"):
            emit(f"{path}/distance_km", "道路距离必须是有限的正数。", "INVALID_ROUTE")
        conditions = route.get("conditions", [])
        if not isinstance(conditions, list) or any(not isinstance(rule, dict) for rule in conditions):
            emit(f"{path}/conditions", "道路开放条件必须以对象列表声明。", "INVALID_ROUTE")

    home = clock.get("home")
    if home is None:
        home = next((row.get("location") for row in world.get("entities", [])
                     if isinstance(row, dict) and row.get("kind") == "player"), None)
    if not isinstance(home, str) or home not in locations:
        if "home" in clock:
            emit("/clock/home", "家必须引用已有地点。", "UNKNOWN_REFERENCE")
        return
    queue = deque([home])
    visited = {home}
    while queue:
        for neighbor in neighbors[queue.popleft()] - visited:
            visited.add(neighbor)
            queue.append(neighbor)
    for key in sorted(locations - visited):
        emit(f"/locations/{key}", f"从 {home} 没有道路可到达 {key}。", "UNREACHABLE_LOCATION", "WARNING")
    for path, start, end in edges:
        if start not in visited and len(neighbors[start]) == len(neighbors[end]) == 1:
            emit(path, f"{start} 与 {end} 之间的道路没有接入其他道路。", "ISOLATED_ROUTE")


def check_references(value, path, references, emit):
    if isinstance(value, list):
        for index, entry in enumerate(value):
            check_references(entry, f"{path}/{index}", references, emit)
    elif isinstance(value, dict):
        for key, entry in value.items():
            field = f"{path}/{key}"
            if key in references:
                if not isinstance(entry, str) or entry not in references[key]:
                    emit(field, f"引用的 {key} 不存在：{entry!r}。", "UNKNOWN_REFERENCE")
            else:
                check_references(entry, field, references, emit)


def check_media(world, directory, emit):
    directory = Path(directory).resolve()
    media_root = (directory / "media").resolve()
    manifest_path = media_root / "manifest.json"
    path = "/media/manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig")) if manifest_path.is_file() else {}
    except (OSError, ValueError) as exc:
        emit(path, f"无法读取素材清单：{exc}", "INVALID_MEDIA_MANIFEST")
        return
    if not isinstance(manifest, dict):
        emit(path, "素材清单必须是 JSON 对象。", "INVALID_MEDIA_MANIFEST")
        return

    files = {}
    for group in ("backgrounds", "portraits", "bgm", "sfx", "voice", "maps", "monsters"):
        entries = manifest.get(group, {})
        if not isinstance(entries, dict):
            emit(f"{path}/{group}", "素材类别必须是对象。", "INVALID_MEDIA_MANIFEST")
            continue
        for key, entry in entries.items():
            relative = entry.get("file") if isinstance(entry, dict) else entry
            entry_path = f"{path}/{group}/{key}"
            if not isinstance(relative, str) or not relative.strip():
                emit(entry_path, "素材条目需要 file 相对路径。", "INVALID_MEDIA_PATH")
                continue
            asset = (directory / relative).resolve()
            if Path(relative).is_absolute() or not asset.is_relative_to(media_root):
                emit(entry_path, f"素材路径必须位于世界包的 media/ 下：{relative}。", "INVALID_MEDIA_PATH")
            elif not asset.is_file():
                emit(entry_path, f"找不到素材文件 {relative}。", "MISSING_MEDIA")
            else:
                files.setdefault(group, set()).add(key)

    event_sounds = manifest.get("event_sounds", {})
    if not isinstance(event_sounds, dict):
        emit(f"{path}/event_sounds", "事件音效必须按事件名声明。", "INVALID_MEDIA_MANIFEST")
    else:
        for event, sound in event_sounds.items():
            if not isinstance(sound, str) or sound not in files.get("sfx", ()):
                emit(f"{path}/event_sounds/{event}", f"事件音效 {sound!r} 没有可用的 sfx 文件。", "MISSING_MEDIA")

    backgrounds = files.get("backgrounds", set())
    locations = world.get("locations", [])
    if isinstance(locations, list):
        missing = []
        for row in locations:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                continue
            key = row.get("background", row["id"])
            if not isinstance(key, str):
                emit(f"/locations/{row['id']}/background", "背景引用必须是素材 ID。", "INVALID_MEDIA_PATH")
            elif key not in backgrounds:
                missing.append(row.get("name", row["id"]))
        if missing:
            message = "以下地点使用共用背景，可补场景图：" if "default" in backgrounds else "以下地点缺少场景图："
            emit("/media/backgrounds", message + "、".join(map(str, missing)), "OPTIONAL_MEDIA", "WARNING")
    map_data = world.get("map")
    if isinstance(map_data, dict) and map_data.get("routes") and "region" not in files.get("maps", ()):
        emit("/media/maps/region", "缺少 maps.region 地图底图，游戏会显示道路示意图。", "OPTIONAL_MEDIA", "WARNING")
