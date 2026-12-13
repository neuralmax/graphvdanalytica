# -*- coding: utf-8 -*-
"""Segment analysis: space syntax measures on street segments (theory/Topic 3 and 4).

A segment is a straight piece of road between two vertices. Segments connect where they share
an end, using the same network as the service area (vertices within the tolerance are one node).

Routes run on directed segment states: a segment is travelled from one end to the other, and a
route passes it only by travelling along it. (A route cannot "bounce" off a segment at a junction
to make a sharp turn look gentle.)

Three distances between neighbouring segments:
  angular      turn angle / 90 (straight on 0, right angle 1, U-turn 2); every change of direction counts
  metric       midpoint to midpoint, in map units (metres)
  topological  1 step

The first round of the analysis is the whole network (rn), every other one has a radius formula (radii_formula.py):
limits for what distance, turns at crossroads and crossroads passed cost. Two rules:
  cheapest route (default)  a segment is inside when some route to it keeps the limits (for d <= r: when its shortest
                            distance is at most r); depth and choice use the angular shortest routes of the whole network
  along the route           (along_route=True; as depthmapX and Space Syntax OpenMapping) the search follows the
                            angularly shortest routes and drops a route once it breaks the limits; a segment is
                            inside when the search reaches it, depth and choice use the routes it found. Never more
                            segments than the cheapest route
Limits joined by "and" must be kept by one and the same route; with "or" keeping one of them is enough.
Distances are midpoint to midpoint, plus 1e-6 for rounding (on a drawn grid many segments are exactly r away).

Per radius (label rn, r400 ...):
  nc       node count: segments in the radius, the segment itself included
  atd      angular total depth: sum of the angular shortest distances to the other segments in the radius
  mtd      metric total depth, ttd topological total depth (fewest steps), to the segments in the radius
  ach      angular choice: ordered pairs (y, z) of other segments, z in the radius of y, whose angular
           shortest path passes the segment
  ach_dmx  angular choice as depthmapX 0.9.1 tulip (1024 bins) gives it, to compare with published values:
           turns in whole bins (floor(angle / 90 * 256.5), each 1/256 of a right angle), ties to the shorter
           metric route, and destinations counted only from the ends (leaves) of the shortest path tree, from
           each segment's first-reached direction; this leaves out part of the routes. Radius r: depthmapX's
           own search, which drops a route once it is longer than r (so a segment may be reached by another
           route inside r). Where routes are exactly equally long (same bins, same metres, as on a drawn
           grid) depthmapX takes the one its queue holds last and this may take another: close, not equal.
           Only for the whole network and for formulas of distance alone, depthmapX has no others
  nach     log(ach + 1) / log(atd + 3)
  nain     nc^1.2 / atd
Where several angular shortest paths are equally short, choice counts one of them (a shortest
path tree per segment) instead of splitting the count.

Shortest paths run in scipy (compiled code) on a graph of 3 nodes per segment: its two directed
states and a start node joined to both. Choice adds up the shortest path trees of many segments at
once with numpy, level by level from the leaves.
"""

import heapq
import math
from collections import defaultdict

import networkx as nx
import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import dijkstra

from .turn_cost_service_area import CROSSROAD, TurnCostNetwork, within_limits

ZERO_COST = 1e-9  # scipy treats a 0 weight as no connection; straight on costs this instead
CHUNK = 32  # segments whose shortest path trees are worked out together
DMX_BINS = 1024  # depthmapX tulip bins
DMX_TURN_BINS = (DMX_BINS // 2 + 1) * 0.5  # depthmapX puts a turn in whole bins of 1/256.5 right angle
NO_COST = 1e-12  # the same for the costs of a radius formula, which are compared with a limit
RADIUS_TOLERANCE = 1e-6  # a segment this close past the radius (rounding of not-round coordinates) is inside


def radius_fields(radius):
	"""Names of the measures written for one round, in output order."""
	names = ['nc', 'atd', 'mtd', 'ttd', 'ach', 'ach_dmx', 'nach', 'nain']
	if not (radius.whole or radius.is_distance):
		names.remove('ach_dmx')
	return ['%s_%s' % (name, radius.label) for name in names]


def street_chains(network):
	"""The network's segments joined into streets between junctions: [[node, node, ...]] per street.

	A street runs from a junction (3 or more segments meet) or a dead end to the next one, also across
	the ends of input roads (a node where exactly 2 segments meet is no junction). A ring with no
	junction at all is one street that starts and ends at the same node.
	Returns (chains, segments of each chain).
	"""
	def is_end(node):
		return len(network.segments_at[node]) != 2

	used, chains, chain_segments = set(), [], []

	def walk(start, first):
		nodes, segments = [start], []
		segment, node = first, start
		while True:
			used.add(segment)
			segments.append(segment)
			node = network._other_end(segment, node)
			nodes.append(node)
			if is_end(node) or node == start:
				return nodes, segments
			segment = [s for s in network.segments_at[node] if s != segment][0]
			if segment in used:  # closed back on itself
				return nodes, segments

	for start in sorted(network.segments_at):
		if is_end(start):
			for first in network.segments_at[start]:
				if first not in used:
					nodes, segments = walk(start, first)
					chains.append(nodes)
					chain_segments.append(segments)
	for first in range(len(network.segments)):  # rings with no junction
		if first not in used:
			nodes, segments = walk(network.segments[first][0], first)
			chains.append(nodes)
			chain_segments.append(segments)
	return chains, chain_segments


def main_road(network, segments):
	"""Id of the road holding most of the length of these segments."""
	share = defaultdict(float)
	for s in segments:
		share[network.segment_road[s]] += network.segments[s][2]
	return max(share, key=share.get)


def chain_geometry(network, chain):
	"""Line through these network nodes."""
	from qgis.core import QgsGeometry, QgsPointXY
	return QgsGeometry.fromPolylineXY([QgsPointXY(*network.node_xy[node]) for node in chain])


class SegmentGraph:
	"""Segments of the roads (or, with pieces=True, streets between junctions) and how they connect, as
	weighted graphs of directed states.

	A node of this graph is a chain of network nodes: one straight segment, or with pieces=True all the
	segments of a street between two junctions (see street_chains). State 2*i travels node i from its
	first network node a to its last b, state 2*i+1 from b to a. Node 2*n+i is the start of i, joined to
	both its states. Turns between two chains are measured on their last straight parts at the junction.
	"""

	def __init__(self, features, tolerance, pieces=False):
		self.network = network = TurnCostNetwork(features, tolerance)
		self.streets = None  # [(first network node, last one, its segments in order)], None when nodes are streets
		street_nodes, street_segments = street_chains(network)
		if pieces:
			self.chains, chain_segments = street_nodes, street_segments
		else:
			self.streets = [(nodes[0], nodes[-1], segments) for nodes, segments in zip(street_nodes, street_segments)]
			self.chains = [[a, b] for a, b, _ in network.segments]
			chain_segments = [[i] for i in range(len(network.segments))]
		n = self.count = len(self.chains)
		self.length = np.array([sum(network.segments[s][2] for s in segments) for segments in chain_segments],
			dtype=float)
		self.road_id = [main_road(network, segments) for segments in chain_segments]
		ends_at = defaultdict(list)  # network node -> (chain, end 0 = first node / 1 = last node, inner neighbour)
		for i, chain in enumerate(self.chains):
			ends_at[chain[0]].append((i, 0, chain[1]))
			ends_at[chain[-1]].append((i, 1, chain[-2]))
		self._angles = {}  # (node i, node j), i < j -> smallest turn angle / 90 between them
		moves = {}  # (state arriving at a network node, state leaving it) -> turn angle / 90
		at_crossroad = {}  # the same -> whether it passes a crossroad there
		for node, ends in ends_at.items():
			for i, end_i, previous in ends:
				arrive = 2 * i if end_i == 1 else 2 * i + 1
				for j, end_j, following in ends:
					if j == i:
						continue
					leave = 2 * j if end_j == 0 else 2 * j + 1
					angle = network.turn_angle(previous, node, following) / 90.0
					if (arrive, leave) not in moves or angle < moves[(arrive, leave)]:
						moves[(arrive, leave)] = angle
						at_crossroad[(arrive, leave)] = len(network.segments_at[node]) >= CROSSROAD
					key = (min(i, j), max(i, j))
					if key not in self._angles or angle < self._angles[key]:
						self._angles[key] = angle
		pairs = np.array(list(moves.keys()), dtype=np.int64).reshape(-1, 2)
		angles = np.array(list(moves.values()), dtype=float)
		half = self.length / 2.0
		metric = half[pairs[:, 0] // 2] + half[pairs[:, 1] // 2]
		self._moves = (pairs, angles * 90.0, np.array([at_crossroad[move] for move in moves], dtype=bool), metric)
		self._costs = {}  # limit of a radius formula -> the graph with its costs
		self.angular = self._matrix(pairs, np.maximum(angles, ZERO_COST))
		self.metric = self._matrix(pairs, np.maximum(metric, ZERO_COST))
		self.topological = self._matrix(pairs, np.ones(len(pairs)))
		# depthmapX order: turns in whole bins first, then metric distance (bins * scale + metric)
		self.dmx_scale = 2.0 * float(self.length.sum()) + 1.0  # more than any route is long
		dmx_bins = np.floor(angles * DMX_TURN_BINS + 1e-9)
		self.dmx = self._matrix(pairs, np.maximum(dmx_bins * self.dmx_scale + metric, ZERO_COST))

	def _matrix(self, pairs, weights, start=ZERO_COST):
		"""Directed state graph plus a start node per segment, joined to both its states (cost ~0)."""
		n = self.count
		starts = np.arange(n)
		rows = np.concatenate([pairs[:, 0], 2 * n + starts, 2 * n + starts])
		cols = np.concatenate([pairs[:, 1], 2 * starts, 2 * starts + 1])
		values = np.concatenate([weights, np.full(2 * n, start)])
		return csr_matrix((values, (rows, cols)), shape=(3 * n, 3 * n))

	def costs(self, limit):
		"""The graph of states with the costs of one limit of a radius formula; for distance alone that is metric."""
		if limit.is_distance:
			return self.metric
		if limit not in self._costs:
			pairs, turns, at_crossroad, metric = self._moves
			passing = np.array([limit(turn) if crossroad else 0.0
				for turn, crossroad in zip(np.round(turns, 6).tolist(), at_crossroad.tolist())], dtype=float)
			self._costs[limit] = self._matrix(pairs, np.maximum(passing + metric * limit.per_metre, NO_COST), NO_COST)
		return self._costs[limit]

	def links_graph(self):
		"""networkx graph of the nodes (0 .. count - 1), linked where they share an end."""
		graph = nx.Graph()
		graph.add_nodes_from(range(self.count))
		graph.add_edges_from(self._angles)
		return graph

	def angle(self, i, j):
		"""Smallest turn angle / 90 between neighbouring segments i and j; None when they do not touch."""
		return self._angles.get((min(i, j), max(i, j)))

	def angular_distance(self, i, j):
		d = dijkstra(self.angular, indices=[2 * self.count + i])[0]
		return float(min(d[2 * j], d[2 * j + 1]))

	def segment_geometry(self, i):
		"""Line of node i: a segment between its two network nodes, or a street through all of its nodes."""
		return chain_geometry(self.network, self.chains[i])


class IntersectionGraph:
	"""Intersections as nodes, the streets between them as links (graph type intersections).

	Nodes: network nodes where a street ends: junctions (3 or more segments meet) and dead ends.
	Links: the streets between them (street_chains), weighted by length; a ring with no junction is left out.
	"""

	def __init__(self, features, tolerance):
		self.network = network = TurnCostNetwork(features, tolerance)
		chains, chain_segments = street_chains(network)
		index = {}
		self.node_xy, self.links = [], []  # links: (node a, node b, length)
		self.link_chains, self.link_road = [], []  # network nodes along every link, the road it is on
		for chain, segments in zip(chains, chain_segments):
			if chain[0] == chain[-1] and len(network.segments_at[chain[0]]) == 2:
				continue  # a ring with no junction has no intersection
			ends = []
			for node in (chain[0], chain[-1]):
				if node not in index:
					index[node] = len(self.node_xy)
					self.node_xy.append(network.node_xy[node])
				ends.append(index[node])
			self.links.append((ends[0], ends[1], sum(network.segments[s][2] for s in segments)))
			self.link_chains.append(chain)
			self.link_road.append(main_road(network, segments))
		self.count = len(self.node_xy)
		self._costs = {}  # limit of a radius formula -> graph of the streets travelled each way, with its costs
		self.degree = [0] * self.count
		self.neighbours = [[] for _ in range(self.count)]  # node -> [(other node, length)]
		for a, b, length in self.links:
			self.degree[a] += 1
			self.degree[b] += 1
			if a != b:
				self.neighbours[a].append((b, length))
				self.neighbours[b].append((a, length))

	def costs(self, limit):
		"""(graph with the costs of one limit of a radius formula, streets, the intersections they lead to). Nodes of the
		graph: street i travelled from its node a to b is 2 * i, back 2 * i + 1; then the intersections as starts. The
		first and the last intersection of a route are not passed, so they cost nothing."""
		if limit not in self._costs:
			streets = 2 * len(self.links)
			leaving = defaultdict(list)  # intersection -> (street, network node after it)
			arriving = []  # (street, intersection, network nodes before it and at it, cost of the street)
			for i, ((a, b, length), chain) in enumerate(zip(self.links, self.link_chains)):
				for street, start, end, nodes in ((2 * i, a, b, chain), (2 * i + 1, b, a, chain[::-1])):
					leaving[start].append((street, nodes[1], length * limit.per_metre))
					arriving.append((street, end, nodes[-2], nodes[-1]))
			rows, columns, costs = [], [], []
			for start, out in leaving.items():
				for street, _, cost in out:
					rows.append(streets + start)
					columns.append(street)
					costs.append(cost)
			for street, node, before, at in arriving:
				crossroad = len(self.network.segments_at[at]) >= CROSSROAD
				for following, after, cost in leaving[node]:
					if following // 2 != street // 2:  # no turning back
						rows.append(street)
						columns.append(following)
						costs.append(cost + (limit(round(self.network.turn_angle(before, at, after), 6)) if crossroad else 0.0))
			size = streets + self.count
			self._costs[limit] = (csr_matrix((np.maximum(costs, NO_COST), (rows, columns)), shape=(size, size)),
				np.array([street for street, *_ in arriving], dtype=np.int64),
				np.array([node for _, node, *_ in arriving], dtype=np.int64))
		return self._costs[limit]

	def within(self, source, radius, dist):
		"""Set of the intersections some route from source reaches within the limits of a radius formula. dist: metric
		shortest distances from source."""
		inside = {source}
		start = 2 * len(self.links) + source
		for limits in radius.alternatives:
			if len(limits) == 1 and limits[0].is_distance:
				inside.update(node for node, metres in dist.items() if metres <= limits[0].bound + RADIUS_TOLERANCE)
				continue
			graphs = [self.costs(limit) for limit in limits]
			_, street, node = graphs[0]
			if len(limits) == 1:
				bound = limits[0].limit + RADIUS_TOLERANCE
				reached = dijkstra(graphs[0][0], indices=start, limit=bound)[street] <= bound
			else:
				moves = _moves_with_costs(self, limits, [matrix for matrix, *_ in graphs])
				routes = within_limits([((0.0,) * len(limits), start)], moves.__getitem__,
					[limit.limit + RADIUS_TOLERANCE for limit in limits])
				reached = np.array([state in routes for state in street.tolist()], dtype=bool)
			inside.update(node[reached].tolist())
		return inside

	def links_graph(self):
		"""networkx graph of the intersections (0 .. count - 1), linked by the streets between them."""
		graph = nx.Graph()
		graph.add_nodes_from(range(self.count))
		graph.add_edges_from((a, b) for a, b, _ in self.links if a != b)
		return graph

	def link_geometry(self, i):
		"""Line of link i, from its node a to its node b."""
		return chain_geometry(self.network, self.link_chains[i])

	def link_halves(self, i):
		"""Link i cut at half its length: (line from its node a to the middle, line from the middle to its node b)."""
		from qgis.core import QgsGeometry
		geometry = self.link_geometry(i)  # kept: its line is gone with it
		line = geometry.constGet()
		middle = line.length() / 2.0
		return QgsGeometry(line.curveSubstring(0.0, middle)), QgsGeometry(line.curveSubstring(middle, line.length()))

	def point_geometry(self, i):
		from qgis.core import QgsGeometry, QgsPointXY
		return QgsGeometry.fromPointXY(QgsPointXY(*self.node_xy[i]))


def spread_from(graph, sources):
	"""Spread from some segments of a SegmentGraph (the entrances of buildings) over all others.

	A thread starts at every source at once and they advance along the streets at the same pace. A thread fills the
	segments it reaches and goes on through them; at a segment that is filled already it ends. So every segment is
	filled by the source nearest along the streets (the first one in sources when equally near).
	Returns the source each segment is filled by; None when no source reaches it.
	"""
	filled = [None] * graph.count
	heap = []  # (metres from the start of the source, number of the source, network node reached)
	for number, source in enumerate(sources):
		filled[source] = source
		start, end = graph.chains[source]  # an entrance is drawn from the building to the road
		heap += [(0.0, number, start), (float(graph.length[source]), number, end)]
	heapq.heapify(heap)
	while heap:
		metres, number, node = heapq.heappop(heap)
		for segment in graph.network.segments_at[node]:
			if filled[segment] is None:
				filled[segment] = sources[number]
				a, b = graph.chains[segment]
				heapq.heappush(heap, (metres + float(graph.length[segment]), number, b if a == node else a))
	return filled


def intersection_fields(radius):
	"""Names of the measures written for one round on the intersections graph, in output order."""
	return ['%s_%s' % (name, radius.label) for name in ('nc', 'ttd', 'mtd', 'ch')]


def intersection_measures(graph, radii, is_canceled=lambda: False, progress=lambda fraction: None):
	"""Measures of every intersection for every round: {field name: numpy array}. None when canceled.

	A node is inside when some route to it keeps the limits of the radius formula (+ RADIUS_TOLERANCE); for a formula of
	distance alone, when its shortest distance does.
	nc:  nodes inside, the node itself included
	ttd: fewest steps (links) to the other nodes inside
	mtd: metric shortest distance to the other nodes inside
	ch:  choice: pairs {y, z} of other nodes, z inside the radius of y, whose metric shortest paths pass the
	     node, split when tied (Brandes); whole network = networkx betweenness with the lengths as weights
	"""
	n = graph.count
	values = {name: np.zeros(n) for radius in radii for name in intersection_fields(radius)}
	by_distance = {radius: math.inf if radius.whole else radius.metres + RADIUS_TOLERANCE
		for radius in radii if radius.whole or radius.is_distance}
	farthest = max(by_distance.get(radius, math.inf) for radius in radii)
	for source in range(n):
		if is_canceled():
			return None
		order, preds, paths, dist = _metric_paths(graph, source, farthest)
		steps = _steps(graph, source)
		for radius in radii:
			label = radius.label
			if radius in by_distance:
				inside = on_the_way = [node for node in order if dist[node] <= by_distance[radius]]
				counted = dict.fromkeys(inside, 1.0)
			else:
				reached = graph.within(source, radius, dist)
				inside, on_the_way = [node for node in order if node in reached], order
				counted = {**dict.fromkeys(order, 0.0), **dict.fromkeys(inside, 1.0)}  # others are only passed
			values['nc_' + label][source] = len(inside)
			values['ttd_' + label][source] = sum(steps[node] for node in inside)
			values['mtd_' + label][source] = sum(dist[node] for node in inside)
			below = dict.fromkeys(on_the_way, 0.0)
			for node in reversed(on_the_way):  # farthest first
				for pred in preds[node]:
					below[pred] += paths[pred] / paths[node] * (counted[node] + below[node])
				if node != source:
					values['ch_' + label][node] += below[node]
		progress((source + 1) / n)
	for radius in radii:
		values['ch_' + radius.label] /= 2.0  # every pair seen from both ends
	return values


def _metric_paths(graph, source, limit):
	"""Dijkstra from source up to limit: (nodes in order of distance, predecessors on shortest paths,
	number of shortest paths, distance). Distances within 1e-9 count as equal (tied paths)."""
	dist, paths, preds = {source: 0.0}, {source: 1.0}, {source: []}
	order, done = [], set()
	heap = [(0.0, source)]
	while heap:
		d, node = heapq.heappop(heap)
		if node in done:
			continue
		done.add(node)
		order.append(node)
		for other, length in graph.neighbours[node]:
			candidate = d + length
			if candidate > limit or other in done:
				continue
			if other not in dist or candidate < dist[other] - 1e-9:
				dist[other], paths[other], preds[other] = candidate, paths[node], [node]
				heapq.heappush(heap, (candidate, other))
			elif abs(candidate - dist[other]) <= 1e-9:
				paths[other] += paths[node]
				preds[other].append(node)
	return order, preds, paths, dist


def _steps(graph, source):
	steps, queue = {source: 0}, [source]
	for node in queue:
		for other, _ in graph.neighbours[node]:
			if other not in steps:
				steps[other] = steps[node] + 1
				queue.append(other)
	return steps


class StreetDistances:
	"""Metric distance and steps between all segments (nodes of a SegmentGraph), midpoint to midpoint.

	A shortest way from one segment to another either stays on their street or leaves the street at one of its
	two junctions and enters the other street at one of its two. So only the junctions need searching, and
	there are far fewer of them than segments.
	"""

	def __init__(self, graph):
		n = graph.count
		if graph.streets is None:  # every node is a street itself
			streets = [(chain[0], chain[-1], [i]) for i, chain in enumerate(graph.chains)]
		else:
			streets = graph.streets
		index = {}
		for a, b, _ in streets:
			index.setdefault(a, len(index))
			index.setdefault(b, len(index))
		self.street = np.empty(n, dtype=np.int64)
		self.ends = np.empty((2, n), dtype=np.int64)  # the junctions at the start and the end of its street
		self.scales = []  # for metres and for steps: (distance to both ends, junction graph)
		for s, (a, b, segments) in enumerate(streets):
			self.street[segments] = s
			self.ends[0, segments], self.ends[1, segments] = index[a], index[b]
		for length in (graph.length, np.ones(n)):
			to_end = np.empty((2, n))
			links = {}  # two streets between the same junctions: the shorter one
			for a, b, segments in streets:
				along = np.cumsum(length[segments])
				to_end[0, segments] = along - length[segments] / 2.0
				to_end[1, segments] = along[-1] - to_end[0, segments]
				key = (index[a], index[b])
				if a != b:
					links[key] = min(along[-1], links.get(key, math.inf))
			rows = [a for a, _ in links] + [b for _, b in links]
			columns = [b for _, b in links] + [a for a, _ in links]
			values = np.maximum(np.array(list(links.values()) * 2, dtype=float), ZERO_COST)
			junctions = coo_matrix((values, (rows, columns)), shape=(len(index), len(index)))
			self.scales.append((to_end, _shortest_links(junctions)))

	def metric(self, rows, limit=math.inf):
		"""(k, n) metres from the segments in rows to every segment; above limit it may be infinite."""
		return self._distances(rows, limit, *self.scales[0])

	def steps(self, rows):
		"""(k, n) fewest steps from the segments in rows to every segment."""
		return np.round(self._distances(rows, math.inf, *self.scales[1]))

	def _distances(self, rows, limit, to_end, junctions):
		searched, place = np.unique(self.ends[:, rows], return_inverse=True)
		place = place.reshape(2, len(rows))
		between = dijkstra(junctions, indices=searched, limit=limit)
		to_junction = np.minimum(between[place[0]] + to_end[0, rows][:, None],
			between[place[1]] + to_end[1, rows][:, None])
		distances = np.minimum(to_junction[:, self.ends[0]] + to_end[0], to_junction[:, self.ends[1]] + to_end[1])
		row, other = np.nonzero(self.street[rows][:, None] == self.street[None, :])  # along their own street
		distances[row, other] = np.minimum(distances[row, other], np.abs(to_end[0, rows[row]] - to_end[0, other]))
		return distances


def _shortest_links(matrix):
	"""csr matrix of a coo matrix, of several links between the same two nodes the shortest one (not their sum)."""
	order = np.lexsort((matrix.data, matrix.col, matrix.row))
	row, col, data = matrix.row[order], matrix.col[order], matrix.data[order]
	first = np.ones(len(row), dtype=bool)
	first[1:] = (row[1:] != row[:-1]) | (col[1:] != col[:-1])
	return csr_matrix((data[first], (row[first], col[first])), shape=matrix.shape)


def _per_segment(distances):
	"""(k, 3n) state distances -> (k, n) segment distances (the nearer of its two states)."""
	n = distances.shape[1] // 3
	return np.minimum(distances[:, 0:2 * n:2], distances[:, 1:2 * n:2])


def _finite(values):
	return np.where(np.isfinite(values), values, 0.0)


def segment_measures(graph, radii, is_canceled=lambda: False, progress=lambda fraction: None, along_route=False):
	"""All measures for every segment and round (RadiusFormula): {field name: numpy array}. None when canceled.

	along_route: the costs of a radius formula are counted along the angular route being searched (see the module notes).
	"""
	n = graph.count
	r_count = len(radii)
	by_distance = [r for r, radius in enumerate(radii) if radius.whole or radius.is_distance]
	limits = np.array([radius.metres if radius.is_distance else math.inf for radius in radii])  # in metres
	route_radii = [r for r, radius in enumerate(radii) if along_route and not radius.whole]
	by_cost = [r for r in range(r_count) if r not in by_distance and r not in route_radii]
	farthest = limits.max() if len(by_distance) == r_count else math.inf
	nc, atd, mtd, ttd, ach, ach_dmx = (np.zeros((n, r_count)) for _ in range(6))
	street_distances = StreetDistances(graph)
	whole_routes = len(route_radii) < r_count  # some round uses the angular shortest routes of the whole network

	for start in range(0, n, CHUNK):
		if is_canceled():
			return None
		rows = np.arange(start, min(n, start + CHUNK))
		k = len(rows)
		starts = 2 * n + rows
		# every route begins with the start link (cost ZERO_COST); take it off again
		dm = street_distances.metric(rows, farthest + RADIUS_TOLERANCE)
		dt = street_distances.steps(rows)
		if whole_routes:
			da_states, pred = dijkstra(graph.angular, indices=starts, return_predecessors=True)
			da_states -= ZERO_COST
			da = _per_segment(da_states)
		other = np.ones((k, n), dtype=bool)
		other[np.arange(k), rows] = False
		inside = np.zeros((k, n, r_count), dtype=bool)
		inside[:, :, by_distance] = (dm[:, :, None] <= limits[None, None, by_distance] + RADIUS_TOLERANCE) & other[:, :, None]
		for r in by_cost:
			inside[:, :, r] = _within(graph, rows, radii[r], dm) & other
		# radius along the route: the search decides what is inside, the depth along its routes, and the choice
		route_depth = {}
		for r in route_radii:
			route_depth[r] = np.full((k, n), np.nan)
			only = radii[r].limits[0] if len(radii[r].limits) == 1 else None
			moves = _route_moves(graph, only or radii[r].limits)
			for a, row in enumerate(rows):
				depth, count = _along_route(graph, row, only.bound if only else radii[r], moves)
				route_depth[r][a] = depth
				inside[a, :, r] = np.isfinite(depth)
				ach[:, r] += count
		inside_f = inside.astype(float)
		nc[rows] = inside.sum(axis=1) + 1
		if whole_routes:
			atd[rows] = np.einsum('kn,knr->kr', _finite(da), inside_f)
		mtd[rows] = np.einsum('kn,knr->kr', _finite(dm), inside_f)
		ttd[rows] = np.einsum('kn,knr->kr', _finite(dt), inside_f)
		for r, depth in route_depth.items():
			atd[rows, r] = np.nansum(depth, axis=1)

		# our choice: every destination through its nearer state (radii along the route are counted above)
		if whole_routes:
			nearer_back = da_states[:, 1:2 * n:2] < da_states[:, 0:2 * n:2]  # (k, n)
			destination = np.zeros((k, 2 * n, r_count))
			state = 2 * np.arange(n)[None, :] + nearer_back
			tree_destinations = inside_f.copy()
			tree_destinations[:, :, route_radii] = 0.0
			np.put_along_axis(destination, state[:, :, None].repeat(r_count, axis=2), tree_destinations, axis=1)
			# the start segment's states become roots: it is not between its own pairs
			descendants = _Forest(pred, keep=2 * n).descendant_sums(destination)  # (k, 2n, rounds)
			ach += _sum_states(descendants, n)

		ach_dmx[:, by_distance] += _depthmapx_choice(graph, starts, rows, limits[by_distance])
		progress(min(n, start + CHUNK) / n)

	measures = {}
	with np.errstate(divide='ignore', invalid='ignore'):
		nach = np.log(ach + 1) / np.log(atd + 3)
		nain = np.where(atd > 0, nc ** 1.2 / np.where(atd > 0, atd, 1), np.nan)
	values = {'nc': nc, 'atd': atd, 'mtd': mtd, 'ttd': ttd, 'ach': ach, 'ach_dmx': ach_dmx, 'nach': nach, 'nain': nain}
	for r, radius in enumerate(radii):
		for name in radius_fields(radius):
			measures[name] = values[name[:-len(radius.label) - 1]][:, r]
	return measures


def _within(graph, rows, radius, metric):
	"""(k, n): whether some route from the segments in rows reaches each segment within the limits of a radius formula.
	metric: their shortest distances."""
	n = graph.count
	inside = np.zeros((len(rows), n), dtype=bool)
	for limits in radius.alternatives:
		bounds = [limit.bound + RADIUS_TOLERANCE for limit in limits]
		if len(limits) == 1 and limits[0].is_distance:
			inside |= metric <= bounds[0]
		elif len(limits) == 1:
			inside |= _per_segment(dijkstra(graph.costs(limits[0]), indices=2 * n + rows, limit=bounds[0])) <= bounds[0]
		else:
			moves = _moves_with_costs(graph, limits, [graph.costs(limit) for limit in limits])
			for a, row in enumerate(rows.tolist()):
				for state in within_limits([((0.0,) * len(limits), 2 * n + row)], moves.__getitem__, bounds):
					if state < 2 * n:
						inside[a, state // 2] = True
	return inside


def _cost_list(matrix):
	return np.where(matrix.data > 2 * ZERO_COST, matrix.data, 0.0).tolist()  # ZERO_COST stands for 0


def _moves_with_costs(graph, limits, matrices):
	"""Moves of every node: [[(next node, (cost for each of limits)), ...]] (kept on the graph). matrices: the graph with
	the costs of each limit."""
	kept = graph.__dict__.setdefault('_moves_kept', {})
	key = tuple(limits)
	if key not in kept:
		first = matrices[0]
		if not all(np.array_equal(first.indptr, m.indptr) and np.array_equal(first.indices, m.indices) for m in matrices):
			raise ValueError('The costs of the limits belong to different links')
		steps = list(zip(first.indices.tolist(), zip(*(_cost_list(matrix) for matrix in matrices))))
		kept[key] = [steps[a:b] for a, b in zip(first.indptr[:-1].tolist(), first.indptr[1:].tolist())]
	return kept[key]


def _route_moves(graph, limits):
	"""Moves of every node: [[(next node, turn angle / 90, cost), ...]] (kept on the graph). limits: one Limit of a
	radius formula, or a list of them; then cost is a tuple with the cost for each."""
	kept = graph.__dict__.setdefault('_route_moves_kept', {})
	one = not isinstance(limits, (list, tuple))
	key = ('distance' if limits.is_distance else limits) if one else tuple(limits)
	if key not in kept:
		moves = _moves_with_costs(graph, [limits] if one else limits, [graph.costs(limit) for limit in ([limits] if one else limits)])
		angular = graph.angular
		turns, start = _cost_list(angular), angular.indptr.tolist()
		if [following for out in moves for following, _ in out] != angular.indices.tolist():
			raise ValueError('The turns and the costs of the limits belong to different links')
		kept[key] = [[(following, turns[start[node] + i], costs[0] if one else costs)
			for i, (following, costs) in enumerate(out)] for node, out in enumerate(moves)]
	return kept[key]


def _along_route(graph, row, limit, moves):
	"""Search from segment row along the angularly shortest routes, dropping a route once it costs more than
	limit (for a distance: metres, midpoint to midpoint along the route). Ties go to the cheaper route.
	limit: the bound of the only limit of a radius formula, or a whole RadiusFormula. moves: its _route_moves.

	Returns (depth, count), arrays over the segments:
	  depth         angular depth of every segment the search reached (through its nearer state), NaN elsewhere
	                and for the start segment itself
	  count         choice: destinations (reached segments) beyond each segment on the search tree
	"""
	n = graph.count
	several = hasattr(limit, 'alternatives')
	if several:
		place = {one: i for i, one in enumerate(limit.limits)}
		groups = [[(place[one], one.bound + RADIUS_TOLERANCE) for one in limits] for limits in limit.alternatives]
	else:
		limit = limit + RADIUS_TOLERANCE
	angle_of, parent, order = {}, {}, []
	found = {}  # node -> its best route so far; a worse one would never be used, so it is not kept
	heap = [(0.0, (0.0,) * len(place) if several else 0.0, 2 * n + row, -1)]
	pop, push = heapq.heappop, heapq.heappush
	while heap:
		angle, cost, node, came_from = pop(heap)
		if node in angle_of:
			continue
		angle_of[node], parent[node] = angle, came_from
		order.append(node)
		for following, turn, step in moves[node]:
			if several:
				total = tuple([a + b for a, b in zip(cost, step)])
				keeps = any(all(total[i] <= bound for i, bound in group) for group in groups)
			else:
				total = cost + step
				keeps = total <= limit
			if keeps:
				route = (angle + turn, total, following, node)
				if following not in found or route < found[following]:
					found[following] = route
					push(heap, route)
	start_states = (2 * row, 2 * row + 1)
	nearer = {}  # segment -> its state reached first (fewer degrees)
	for node in order:
		if node < 2 * n and node not in start_states and node // 2 not in nearer:
			nearer[node // 2] = node
	depth = np.full(n, np.nan)
	for segment, node in nearer.items():
		depth[segment] = angle_of[node]
	destination = set(nearer.values())
	count = np.zeros(n)
	below = {}
	for node in reversed(order):  # leaves first
		up = parent[node]
		if up < 0:
			continue
		here = below.get(node, 0) + (node in destination)
		below[up] = below.get(up, 0) + here
	for node, value in below.items():
		if node < 2 * n and node not in start_states:
			count[node // 2] += value
	return depth, count


def _sum_states(per_state, n):
	"""(k, 3n, r) -> (n, r): add both states of every segment over all k sources."""
	return per_state[:, 0:2 * n:2].sum(axis=0) + per_state[:, 1:2 * n:2].sum(axis=0)


def _depthmapx_choice(graph, starts, rows, limits):
	"""depthmapX tulip choice contribution of the start segments in rows: (n, radii).

	Radius n: one shortest path tree per start (scipy). A metric radius: depthmapX's own search,
	which drops every route once it gets longer than the radius (a segment may then be reached by
	another route that stays inside), so it is searched separately per start in Python; such a
	search stays local and is quick.
	"""
	n = graph.count
	result = np.zeros((n, len(limits)))
	whole = [r for r, limit in enumerate(limits) if math.isinf(limit)]
	if whole:
		result[:, whole] = _depthmapx_choice_whole(graph, starts, rows)[:, None]
	for r, limit in enumerate(limits):
		if not math.isinf(limit):
			for row in rows:
				_depthmapx_choice_radius(graph, row, limit, result[:, r])
	return result


def _dmx_adjacency(graph):
	"""Outgoing moves of every node in the depthmapX graph: [[(next node, cost), ...], ...] (kept on the graph)."""
	if getattr(graph, '_dmx_moves', None) is None:
		matrix = graph.dmx
		graph._dmx_moves = [list(zip(matrix.indices[matrix.indptr[i]:matrix.indptr[i + 1]].tolist(),
			matrix.data[matrix.indptr[i]:matrix.indptr[i + 1]].tolist())) for i in range(matrix.shape[0])]
	return graph._dmx_moves


def _depthmapx_choice_radius(graph, row, limit, out):
	"""Add depthmapX's choice within radius limit, from start segment row, to out (per segment)."""
	n = graph.count
	moves = _dmx_adjacency(graph)
	scale = graph.dmx_scale
	inside = limit + RADIUS_TOLERANCE
	start = 2 * n + row
	best, parent, order = {}, {}, []
	found = {}  # node -> its best route so far; a worse one would never be used, so it is not kept
	heap = [(0.0, start, -1)]
	pop, push = heapq.heappop, heapq.heappush
	while heap:
		cost, node, came_from = pop(heap)
		if node in best:
			continue
		best[node] = cost
		parent[node] = came_from
		order.append(node)
		for following, step in moves[node]:
			total = cost + step
			route = (total, following, node)
			if following in found and route >= found[following]:
				continue
			if total - total // scale * scale <= inside:  # the route's midpoint-to-midpoint length stays inside
				found[following] = route
				push(heap, route)
	start_states = (2 * row, 2 * row + 1)
	children = {}
	for node in order:
		if parent[node] >= 0:
			children[parent[node]] = children.get(parent[node], 0) + 1
	# each reached segment's first-reached direction: fewer bins, a tie goes to the second state
	first = {}
	for node in order:
		if node >= 2 * n or node in start_states:
			continue
		segment, bins = node // 2, math.floor(best[node] / scale)
		if segment not in first or bins < first[segment][1] or (bins == first[segment][1] and node % 2 == 1):
			first[segment] = (node, bins)
	on_route = set()
	for node, _ in first.values():
		if node in children:
			continue  # not a leaf
		while node not in on_route and node != start and node not in start_states:
			on_route.add(node)
			node = parent[node]
	below = {}
	for node in reversed(order):  # leaves first
		if node in on_route:
			up = parent[node]
			below[up] = below.get(up, 0) + below.get(node, 0) + 1
	for node, count in below.items():
		if node < 2 * n and node not in start_states:
			out[node // 2] += count


def _depthmapx_choice_whole(graph, starts, rows):
	"""depthmapX tulip choice for radius n, contribution of the start segments in rows: (n,)."""
	n = graph.count
	k = len(rows)
	cost, pred = dijkstra(graph.dmx, indices=starts, return_predecessors=True)
	cost, pred = cost[:, :2 * n], pred[:, :2 * n]  # the segment states; start nodes are left out
	reached = np.isfinite(cost)
	bins = np.where(reached, np.floor(cost / graph.dmx_scale), np.inf)
	start_state = np.zeros((k, 2 * n), dtype=bool)
	start_state[np.arange(k), 2 * rows] = True
	start_state[np.arange(k), 2 * rows + 1] = True
	# a leaf is a reached state that is no state's parent
	parent = pred.astype(np.int64)
	has_parent = (parent >= 0) & (parent < 2 * n)
	flat_parent = (parent + (np.arange(k) * 2 * n)[:, None])[has_parent]
	children = np.bincount(flat_parent, minlength=k * 2 * n).reshape(k, 2 * n)
	leaf = reached & (children == 0)
	# the first-reached direction: fewer bins; a tie goes to the second state (as depthmapX)
	first_back = bins[:, 1::2] <= bins[:, 0::2]
	chosen = np.zeros((k, 2 * n), dtype=bool)
	chosen[:, 0::2] = ~first_back & reached[:, 0::2]
	chosen[:, 1::2] = first_back & reached[:, 1::2]
	leaves = (chosen & leaf & ~start_state).astype(float)[:, :, None]
	forest = _Forest(pred)  # the start segment's states are roots (their parent is the start node)
	# states on the way from the start to a counted leaf (the leaf included) are destinations
	on_route = ((forest.descendant_sums(leaves) + leaves) > 0) & ~start_state[:, :, None]
	choice = forest.descendant_sums(on_route.astype(float))
	return _sum_states(choice, n)[:, 0]


class _Forest:
	"""k shortest path trees (one per source row, from scipy predecessors), ready for descendant sums.

	Only the first `keep` nodes of every tree are used; a node whose parent is outside them
	(e.g. the start segment's states, whose parent is the start node) becomes a root.
	"""

	def __init__(self, pred, keep=None):
		k, size = pred.shape
		keep = size if keep is None else keep
		self.shape = (k, keep)
		total = k * keep
		own = np.arange(total, dtype=np.int32)
		parent = pred[:, :keep].astype(np.int32).ravel()
		self.root = (parent < 0) | (parent >= keep)
		parent += np.repeat(np.arange(k, dtype=np.int32) * keep, keep)
		parent[self.root] = own[self.root]
		# depth in the tree by pointer jumping: log2(depth) numpy steps
		depth, ancestor = (~self.root).astype(np.int32), parent
		while True:
			further = depth[ancestor]
			if not further.any():  # every node has come to its root
				break
			depth = depth + further
			ancestor = ancestor[ancestor]
		# nodes ordered by depth, so the parents of one level are all in the level before
		deepest = int(depth.max()) if total else 0
		self.order = np.argsort(depth.astype(np.int16) if deepest < 32767 else depth, kind='stable')
		self.level_ends = np.cumsum(np.bincount(depth, minlength=1))
		place = np.empty(total, dtype=np.int32)
		place[self.order] = own
		self.parent = place[parent[self.order]]  # place in the order of the parent of every node of the order

	def descendant_sums(self, values):
		"""(k, keep, c) -> (k, keep, c): for every node, the sum of values over its descendants (itself excluded)."""
		k, keep = self.shape
		values = values.reshape(k * keep, -1)
		result = np.zeros(values.shape)
		starts = np.concatenate([[0], self.level_ends])
		for column in range(values.shape[1]):
			ordered = values[self.order, column].astype(float)
			sums = np.zeros(len(ordered))
			for level in range(len(starts) - 2, 1, -1):  # leaves first; the sums of roots (level 0) are not needed
				lo, hi, above = starts[level], starts[level + 1], starts[level - 1]
				sums[above:lo] = np.bincount(self.parent[lo:hi] - above, weights=sums[lo:hi] + ordered[lo:hi],
					minlength=lo - above)
			result[self.order, column] = sums
		return result.reshape(k, keep, -1)
