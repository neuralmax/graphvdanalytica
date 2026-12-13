# -*- coding: utf-8 -*-
"""Service area that also counts the cost of turning at crossroads.

An alternative to native:serviceareafrompoint, which only counts distance.

The network is built the same way as the QGIS one: every road is cut into segments
between its vertices, and vertices closer than the tolerance become one node. Roads
that cross between vertices (a bridge) are not connected.

Going from one segment to the next through a crossroad (a node where 3 or more
segments meet) costs a turn cost. The angle is how far the direction changes:
0 straight on, 90 for a right angle, 180 for a U-turn. The turn cost is either
a number (number * angle / 90) or a function (angle in degrees, segments meeting at
the crossroad) -> cost, such as a Limit of radii_formula.py; negative or missing results count as 0.
Going along a road costs per_metre for every map unit (1: the cost is a distance; 0: only crossroads count, and
segments are reached whole). Passing a node
where only 2 segments meet (a bend, or one road continuing another) costs nothing.

The search remembers the direction it arrived from (it runs on segments, not nodes),
so a longer route that goes straight on can beat a shorter one that has to turn.
"""

import heapq
import math
import operator
from collections import defaultdict

from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsSpatialIndex

SAME_POINT = 1e-6
SAME_COST = 1e-9  # costs this close are equal
CROSSROAD = 3  # segments meeting at a node; fewer is a bend or a dead end


def within_limits(starts, moves, bounds):
	"""Routes that keep several limits at once: {state: [costs, ...]} of everything they reach.

	starts: [(costs, state)]; moves(state): [(next state, costs)]; a costs is a tuple with one number per limit, added up
	along the route and never above bounds. A state can be reached cheaply for one limit by one route and cheaply for
	another limit by another route, and either may be the one that gets further, so every route is kept that no other
	route to the same state beats in all costs.
	"""
	settled = defaultdict(list)
	heap = [start for start in starts if all(cost <= bound for cost, bound in zip(start[0], bounds))]
	heapq.heapify(heap)

	def beaten(costs, state):
		return any(all(a <= b + SAME_COST for a, b in zip(other, costs)) for other in settled.get(state, ()))

	while heap:
		costs, state = heapq.heappop(heap)
		if beaten(costs, state):
			continue
		settled[state].append(costs)
		for following, step in moves(state):
			total = tuple(map(operator.add, costs, step))
			if all(map(operator.le, total, bounds)) and not beaten(total, following):
				heapq.heappush(heap, (total, following))
	return settled


class TurnCostNetwork:
	"""Road network for many service area searches with turn costs. Build once, search from many points."""

	def __init__(self, features, tolerance):
		self.tolerance = tolerance
		self.node_xy = []  # node id -> (x, y)
		self._exact_nodes = {}  # (x, y) -> node id, for tolerance 0
		self._node_cells = defaultdict(list)  # grid cell -> node ids, for tolerance > 0
		self.segments = []  # segment id -> (node a, node b, length)
		self.segment_road = []  # segment id -> id of the road (feature) it belongs to
		self.segments_at = defaultdict(list)  # node id -> segment ids touching it
		for feature in features:
			for part in feature.geometry().constParts():
				nodes = [self._node_at(vertex.x(), vertex.y()) for vertex in part.vertices()]
				for a, b in zip(nodes, nodes[1:]):
					if a != b:
						self._add_segment(a, b, feature.id())
		self._moves = {}  # limits -> {(segment, from node): the segments after it}, see lines_within
		self._turn_tables = {}  # turn cost -> its costs at every crossroad
		self._index = QgsSpatialIndex(QgsSpatialIndex.FlagStoreFeatureGeometries)
		for segment_id, (a, b, _) in enumerate(self.segments):
			feature = QgsFeature(segment_id)
			feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*self.node_xy[a]), QgsPointXY(*self.node_xy[b])]))
			self._index.addFeature(feature)

	def _node_at(self, x, y):
		"""Node at x, y: an existing node within the tolerance (the nearest), otherwise a new one."""
		if self.tolerance <= 0:
			node = self._exact_nodes.get((x, y))
			if node is None:
				node = self._exact_nodes[(x, y)] = self._new_node(x, y)
			return node
		cx, cy = math.floor(x / self.tolerance), math.floor(y / self.tolerance)
		nearest, nearest_distance = None, self.tolerance * self.tolerance
		for dx in (-1, 0, 1):
			for dy in (-1, 0, 1):
				for node in self._node_cells.get((cx + dx, cy + dy), ()):
					nx_, ny_ = self.node_xy[node]
					distance = (x - nx_) ** 2 + (y - ny_) ** 2
					if distance <= nearest_distance:
						nearest, nearest_distance = node, distance
		if nearest is None:
			nearest = self._new_node(x, y)
			self._node_cells[(cx, cy)].append(nearest)
		return nearest

	def _new_node(self, x, y):
		self.node_xy.append((x, y))
		return len(self.node_xy) - 1

	def _add_segment(self, a, b, road_id):
		(ax, ay), (bx, by) = self.node_xy[a], self.node_xy[b]
		self.segments.append((a, b, math.hypot(bx - ax, by - ay)))
		self.segment_road.append(road_id)
		segment_id = len(self.segments) - 1
		self.segments_at[a].append(segment_id)
		self.segments_at[b].append(segment_id)

	def _other_end(self, segment_id, node):
		a, b, _ = self.segments[segment_id]
		return b if node == a else a

	def turn_angle(self, previous, node, following):
		"""Change of direction in degrees going previous -> node -> following (0 straight on, 180 U-turn)."""
		(px, py), (x, y), (fx, fy) = self.node_xy[previous], self.node_xy[node], self.node_xy[following]
		ux, uy, vx, vy = x - px, y - py, fx - x, fy - y
		norm = math.hypot(ux, uy) * math.hypot(vx, vy)
		if norm == 0:
			return 0.0
		return math.degrees(math.acos(max(-1.0, min(1.0, (ux * vx + uy * vy) / norm))))

	def turn_costs(self, turn_cost):
		"""{(segment in, crossroad node, segment out): metres} for every way through every crossroad.

		Worked out once per turn cost and kept for the next searches.
		"""
		if turn_cost in self._turn_tables:
			return self._turn_tables[turn_cost]
		if callable(turn_cost):
			function = turn_cost
		else:
			per_right_angle = float(turn_cost or 0.0)
			function = lambda angle, size: per_right_angle * angle / 90.0
		table = {}
		for node, segments in self.segments_at.items():
			if len(segments) < CROSSROAD:
				continue
			for segment in segments:
				previous = self._other_end(segment, node)
				for following in segments:
					if following != segment:
						cost = function(self.turn_angle(previous, node, self._other_end(following, node)), len(segments))
						table[(segment, node, following)] = max(0.0, float(cost)) if cost else 0.0
		self._turn_tables[turn_cost] = table
		return table

	def reachable_lines(self, start_point, budget, turn_cost, per_metre=1.0):
		"""The stretches of reachable_stretches as line geometries."""
		return [_line(*stretch) for stretch in self.reachable_stretches(start_point, budget, turn_cost, per_metre)]

	def reachable_stretches(self, start_point, budget, turn_cost, per_metre=1.0):
		"""Stretches of road (x1, y1, x2, y2) reachable from start_point (a point geometry, or a list of them searched at once)
		within budget, counting distance (per_metre for every map unit) and turns.

		With several start points every place gets the cost from its cheapest start, so a stretch
		reached from two starts is drawn once. Segments that are only partly reachable are cut where
		the budget runs out.
		turn_cost: a number (metres for a 90 degree turn) or a function (angle, crossroad size) -> metres.
		"""
		if not self.segments:
			return []
		turn_costs = self.turn_costs(turn_cost)
		if not per_metre:
			budget += SAME_POINT  # whole segments: one that costs exactly the budget is reached
		share = lambda left, length: min(1.0, left / (length * per_metre)) if per_metre else 1.0  # noqa: E731
		start_points = start_point if isinstance(start_point, (list, tuple)) else [start_point]

		departure = {}  # (segment, from node) -> cheapest cost of starting along that segment
		arrival = {}  # (segment, to node) -> cheapest cost of reaching its end
		queue = []

		def depart(segment, from_node, cost):
			if cost >= budget or cost >= departure.get((segment, from_node), math.inf):
				return
			departure[(segment, from_node)] = cost
			to_node = self._other_end(segment, from_node)
			reached = cost + self.segments[segment][2] * per_metre
			if reached < budget and reached < arrival.get((segment, to_node), math.inf):
				arrival[(segment, to_node)] = reached
				heapq.heappush(queue, (reached, segment, to_node))

		lines = []
		for start in start_points:
			p = start.asPoint()
			segment_id, along = self._nearest(p)
			a, b, length = self.segments[segment_id]
			(ax, ay), (bx, by) = self.node_xy[a], self.node_xy[b]
			if along <= SAME_POINT or length - along <= SAME_POINT:
				start_node = a if along <= SAME_POINT else b
				for segment in self.segments_at[start_node]:  # no turn cost where the search starts
					depart(segment, start_node, 0.0)
			else:
				sx, sy = ax + (bx - ax) * along / length, ay + (by - ay) * along / length
				for node, distance in ((a, along), (b, length - along)):
					nx_, ny_ = self.node_xy[node]
					fraction = share(budget, distance)
					lines.append((sx, sy, sx + (nx_ - sx) * fraction, sy + (ny_ - sy) * fraction))
					cost = distance * per_metre
					if cost < budget and cost < arrival.get((segment_id, node), math.inf):
						arrival[(segment_id, node)] = cost
						heapq.heappush(queue, (cost, segment_id, node))

		while queue:
			cost, segment, node = heapq.heappop(queue)
			if cost > arrival[(segment, node)]:
				continue
			for following in self.segments_at[node]:
				if following != segment:
					depart(following, node, cost + turn_costs.get((segment, node, following), 0.0))

		# A segment entered from both ends is drawn whole when the two reaches meet, so nothing twice.
		reach = defaultdict(dict)  # segment -> {from node: fraction of the segment reached}
		for (segment, from_node), cost in departure.items():
			reach[segment][from_node] = share(budget - cost, self.segments[segment][2])
		for segment, fractions in reach.items():
			a, b, _ = self.segments[segment]
			if len(fractions) == 2 and sum(fractions.values()) >= 1.0:
				fractions = {a: 1.0}
			for from_node, fraction in fractions.items():
				(fx, fy), (tx, ty) = self.node_xy[from_node], self.node_xy[self._other_end(segment, from_node)]
				lines.append((fx, fy, fx + (tx - fx) * fraction, fy + (ty - fy) * fraction))
		return lines

	def hull(self, start_point, radius):
		"""Convex hull of the roads reachable from start_point (a point geometry, or a list of them searched at once)
		within the limits of a radii formula. Flat (a line) when they are on one line."""
		ends = set()
		for limits in radius.alternatives:
			for x1, y1, x2, y2 in self.stretches_within(start_point, limits):
				ends.add((x1, y1))
				ends.add((x2, y2))
		return QgsGeometry.fromMultiPointXY([QgsPointXY(x, y) for x, y in sorted(ends)]).convexHull()

	def lines_within(self, start_point, limits):
		"""The stretches of stretches_within as line geometries."""
		return [_line(*stretch) for stretch in self.stretches_within(start_point, limits)]

	def stretches_within(self, start_point, limits):
		"""Stretches of road (x1, y1, x2, y2) reachable from start_point (as in reachable_stretches) by routes that keep every one of limits
		(radii_formula.Limit). A segment is cut where the first limit runs out."""
		if len(limits) == 1:
			return self.reachable_stretches(start_point, limits[0].limit, limits[0], limits[0].per_metre)
		if not self.segments:
			return []
		limits = tuple(limits)
		# a limit without distance is kept or not at a crossroad: one that is exactly used up is kept
		bounds = [limit.limit if limit.per_metre else limit.limit + SAME_POINT for limit in limits]
		tables = [self.turn_costs(limit) for limit in limits]
		rates = [limit.per_metre for limit in limits]
		known = self._moves.setdefault(limits, {})

		def after(segment, node, along):
			"""Departures from node, coming from segment, with their costs on top of those of along map units."""
			base = [along * rate for rate in rates]
			return [((following, node), tuple(cost + table.get((segment, node, following), 0.0)
				for cost, table in zip(base, tables))) for following in self.segments_at[node] if following != segment]

		def moves(state):  # a state is the start of a segment: (segment, from node)
			if state not in known:
				segment, from_node = state
				known[state] = after(segment, self._other_end(segment, from_node), self.segments[segment][2])
			return known[state]

		def share(costs, length):
			return max(0.0, min([1.0] + [(bound - cost) / (length * rate)
				for bound, cost, rate in zip(bounds, costs, rates) if rate]))

		nothing = (0.0,) * len(limits)
		starts, lines = [], []
		for start in start_point if isinstance(start_point, (list, tuple)) else [start_point]:
			segment, along = self._nearest(start.asPoint())
			a, b, length = self.segments[segment]
			if along <= SAME_POINT or length - along <= SAME_POINT:
				node = a if along <= SAME_POINT else b
				starts += [(nothing, (following, node)) for following in self.segments_at[node]]
				continue
			(ax, ay), (bx, by) = self.node_xy[a], self.node_xy[b]
			sx, sy = ax + (bx - ax) * along / length, ay + (by - ay) * along / length
			for node, distance in ((a, along), (b, length - along)):
				nx_, ny_ = self.node_xy[node]
				fraction = share(nothing, distance)
				lines.append((sx, sy, sx + (nx_ - sx) * fraction, sy + (ny_ - sy) * fraction))
				starts += [(costs, state) for state, costs in after(segment, node, distance)]
		for (segment, from_node), routes in within_limits(starts, moves, bounds).items():
			fraction = max(share(costs, self.segments[segment][2]) for costs in routes)
			(fx, fy), (tx, ty) = self.node_xy[from_node], self.node_xy[self._other_end(segment, from_node)]
			lines.append((fx, fy, fx + (tx - fx) * fraction, fy + (ty - fy) * fraction))
		return lines

	def _nearest(self, p):
		"""The segment nearest to a point, and how far along it the point is."""
		segment = self._index.nearestNeighbor(p, 1)[0]
		a, b, length = self.segments[segment]
		(ax, ay), (bx, by) = self.node_xy[a], self.node_xy[b]
		along = ((p.x() - ax) * (bx - ax) + (p.y() - ay) * (by - ay)) / length
		return segment, max(0.0, min(length, along))


def _line(x1, y1, x2, y2):
	return QgsGeometry.fromPolylineXY([QgsPointXY(x1, y1), QgsPointXY(x2, y2)])
