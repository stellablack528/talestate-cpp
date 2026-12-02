"""Travel estimates and itineraries use the same open roads as the engine."""

from heapq import heappop, heappush
from math import ceil


class TravelMap:
    def __init__(self, definition):
        self.definition = definition
        self.routes = definition.get("routes", [])
        self.speed = definition.get("walking_speed_kmh", 4)
        self.modes = {"walk": {"label": "步行"}, **definition.get("travel_modes", {})}

    def options(self, route):
        return {"walk": {"minutes": self.minutes(route["distance_km"]), "cost": 0}, **route.get("modes", {})}

    def neighbors(self, location, routes=None, *, weight="distance_km"):
        for route in self.routes if routes is None else routes:
            a, b = route["from"], route["to"]
            if a == location:
                yield b, route[weight]
            elif b == location:
                yield a, route[weight]

    def distance(self, start, destination, routes=None):
        return self.shortest_path(start, destination, routes)[0]

    def shortest_path(self, start, destination, routes=None, *, weight="distance_km"):
        queue, best = [(0, start)], {start: 0}
        previous = {}
        while queue:
            distance, node = heappop(queue)
            if node == destination:
                path = [node]
                while node != start:
                    node = previous[node]
                    path.append(node)
                return distance, list(reversed(path))
            if distance > best[node]:
                continue
            for neighbor, length in self.neighbors(node, routes, weight=weight):
                candidate = distance + length
                if candidate < best.get(neighbor, float("inf")):
                    best[neighbor] = candidate
                    previous[neighbor] = node
                    heappush(queue, (candidate, neighbor))
        return float("inf"), []

    def minutes(self, distance):
        return ceil(distance / self.speed * 60)

    def itineraries(self, start, destination, mode, routes, actions, balance, planned):
        if start == destination:
            return []
        roads = [{**road, **road["options"][mode]} for road in routes if mode in road["options"]]
        minutes_bound = 1 + sum(road["minutes"] for road in roads)
        for road in roads:
            road["fare_priority"] = road.get("cost", 0) * minutes_bound + road["minutes"]
        legs = {frozenset((road["from"], road["to"])): road for road in roads}
        onward = [road for road in roads if start not in (road["from"], road["to"])]
        legal = {action["target"]: action["id"] for action in actions if action.get("travel_mode") == mode}
        if (len(planned) < 2 or planned[0] != start or planned[-1] != destination
                or any(frozenset(edge) not in legs for edge in zip(planned, planned[1:]))):
            planned = []
        itineraries = {}
        for first, _ in self.neighbors(start, roads):
            _, fastest = self.shortest_path(first, destination, onward, weight="minutes")
            _, cheapest = self.shortest_path(first, destination, onward, weight="fare_priority")
            tails = [fastest, cheapest]
            if planned and planned[1] == first:
                tails.insert(0, planned[1:])
            for tail in tails:
                if not tail:
                    continue
                path = [start, *tail]
                trip = [legs[frozenset(edge)] for edge in zip(path, path[1:])]
                cost = sum(leg.get("cost", 0) for leg in trip)
                itineraries[tuple(path)] = {
                    "path": path, "minutes": sum(leg["minutes"] for leg in trip),
                    "cost": cost, "shortfall": max(0, cost - balance),
                    "first_cost": trip[0].get("cost", 0), "first_action": legal.get(first),
                }
        return sorted(itineraries.values(), key=lambda route: (
            not route["first_action"] or bool(route["shortfall"]), route["shortfall"],
            route["path"] != planned, route["minutes"], len(route["path"]),
        ))[:2]
