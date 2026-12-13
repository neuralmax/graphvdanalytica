# -*- coding: utf-8 -*-
"""
Geometry and graph steps of the GraphVDAnalytica analysis.

These functions only work with QGIS geometries and features. They do not use
Processing, output layers or the project, so they can be tested on their own.
"""

import math
from collections import defaultdict
from types import SimpleNamespace

import networkx as nx
from qgis.core import (
	QgsFeature,
	QgsGeometry,
	QgsLineString,
	QgsMultiLineString,
	QgsPoint,
	QgsSpatialIndex,
	QgsWkbTypes,
)

# Options of ENUM_HULL_CENTER: where the service area of a road starts.
HULL_CENTERS = ['road start', 'road middle', 'all road vertices (one service area from all of them)',
	'intersections (where the road meets other roads; none: road middle)', 'building entrance',
	'graph node (every node has its own hull, starting at its point; default)']
POLYLINE_START = 0
POLYLINE_MIDDLE = 1
ALL_ROAD_VERTICES = 2
INTERSECTIONS = 3
BUILDING_ENTRANCE = 4  # buildings get entrance lines; only entrances get hulls, starting at the building
GRAPH_NODE = 5  # not per road but per node of the graph; of a whole road the point is its middle


def service_area_start_point(geometry, hull_center):
	"""Point geometry where the service area of a road starts.

	road start: the first vertex of the road.
	road middle, graph node: the point halfway along the road.
	building entrance: the first vertex of an entrance line, which is the end touching its building.
	The other options use road middle (all road vertices, intersections: see service_area_start_points).
	"""
	if hull_center in (POLYLINE_START, BUILDING_ENTRANCE):
		first_vertex = geometry.vertices().next()
		return QgsGeometry(first_vertex.clone())
	return geometry.interpolate(geometry.length() / 2.0)


def service_area_start_points(geometry, hull_center, crossings=()):
	"""Point geometries where the service area of a road starts, all searched at once.

	all road vertices: every vertex of the road, each place once (a closed road repeats no vertex).
	intersections: every point where the road crosses or touches another road (crossings: the
	geometries of find_crossings), each place once; overlaps along a line give none. A road
	meeting no other road starts at its middle.
	The other options: the one point of service_area_start_point.
	"""
	if hull_center == ALL_ROAD_VERTICES:
		vertices = geometry.vertices()
	elif hull_center == INTERSECTIONS:
		vertices = [vertex for crossing in crossings
			if crossing.type() == QgsWkbTypes.PointGeometry for vertex in crossing.vertices()]
	else:
		vertices = []
	points, seen = [], set()
	for vertex in vertices:
		key = (vertex.x(), vertex.y())
		if key not in seen:
			seen.add(key)
			points.append(QgsGeometry(vertex.clone()))
	if not points:
		middle = POLYLINE_MIDDLE if hull_center in (ALL_ROAD_VERTICES, INTERSECTIONS) else hull_center
		return [service_area_start_point(geometry, middle)]
	return points


def convex_hull_of(geometries):
	"""Convex hull around all geometries together.

	It can be flat (a line) or a single point when the geometries are on one line or one point.
	"""
	return QgsGeometry.collectGeometry(geometries).convexHull()


class RoadIndex:
	"""Spatial index of roads: finds the roads whose bounding box meets a rectangle.

	Roads come back in their original order, so results do not depend on the index.
	"""

	def __init__(self, features):
		self.features = list(features)
		self.position = {feature.id(): i for i, feature in enumerate(self.features)}
		self.index = QgsSpatialIndex()
		for feature in self.features:
			self.index.addFeature(feature)

	def near(self, rectangle):
		positions = sorted(self.position[i] for i in self.index.intersects(rectangle))
		return [self.features[p] for p in positions]


def find_crossings(feature, features, road_index=None):
	"""Yield (other_feature, crossing_geometry) for every other road that touches or crosses this road.

	With a RoadIndex only roads whose bounding box meets this road's are checked;
	without it every other road is checked (time grows with the square of the road count).
	"""
	geometry = feature.geometry()
	engine = QgsGeometry.createGeometryEngine(geometry.constGet())
	engine.prepareGeometry()
	candidates = road_index.near(geometry.boundingBox()) if road_index is not None else features
	for other in candidates:
		if other is feature:
			continue
		if engine.intersects(other.geometry().constGet()):
			yield other, geometry.intersection(other.geometry())


def is_single_point(geometry):
	"""True when the crossing is exactly one point; False for several points or an overlap (a line)."""
	return geometry.type() == QgsWkbTypes.PointGeometry and QgsWkbTypes.isSingleType(geometry.wkbType())


def next_vertex_after(geometry, point):
	"""The vertex next to the vertex of geometry that is closest to point."""
	_, _, before, after, _ = geometry.closestVertex(point)
	return geometry.vertexAt(max(before, after))  # one of them is -1 at the ends of a line


def intersection_angle(geometry_a, geometry_b, point):
	"""Angle in degrees between two roads at their crossing point.

	Measured from road a to road b, each road's direction taken from the crossing
	towards its next vertex. Result is between -180 and 180.
	"""
	next_a = next_vertex_after(geometry_a, point)
	next_b = next_vertex_after(geometry_b, point)
	xa = next_a.x() - point.x()
	ya = next_a.y() - point.y()
	xb = next_b.x() - point.x()
	yb = next_b.y() - point.y()
	dot = xa * xb + ya * yb
	det = xa * yb - ya * xb
	angle = math.degrees(math.atan2(det, dot))
	if angle > 180:  # atan2 never returns more than 180; kept from the original code
		angle = 360 - angle
	return angle


# --- Islands ---------------------------------------------------------------------

def shared_vertex_graph(features, tolerance):
	"""Graph of roads that share a vertex: a vertex of one is within tolerance of a vertex of the other.

	This is how the service area network connects roads. Roads that only cross
	between vertices (e.g. a bridge) are not connected. Z values are ignored.

	Vertices are sorted into grid cells as wide as the tolerance, so each vertex is
	only compared with vertices in its own and the 8 neighbouring cells.
	"""
	graph = nx.Graph()
	graph.add_nodes_from(feature.id() for feature in features)
	if tolerance <= 0:
		# Exact match: vertices with identical x, y.
		roads_at = defaultdict(set)
		for feature in features:
			for vertex in feature.geometry().vertices():
				roads_at[(vertex.x(), vertex.y())].add(feature.id())
		for road_ids in roads_at.values():
			_link_all(graph, road_ids)
		return graph

	cells = defaultdict(list)  # (cell x, cell y) -> [(x, y, road id)]
	for feature in features:
		for vertex in feature.geometry().vertices():
			x, y = vertex.x(), vertex.y()
			cells[(math.floor(x / tolerance), math.floor(y / tolerance))].append((x, y, feature.id()))
	limit = tolerance * tolerance
	for (cx, cy), vertices in cells.items():
		for dx in (-1, 0, 1):
			for dy in (-1, 0, 1):
				neighbours = cells.get((cx + dx, cy + dy))
				if not neighbours:
					continue
				for x, y, road_id in vertices:
					for nx_, ny_, other_id in neighbours:
						if other_id != road_id and (x - nx_) ** 2 + (y - ny_) ** 2 <= limit:
							graph.add_edge(road_id, other_id)
	return graph


def _link_all(graph, road_ids):
	"""Connect every road in road_ids with every other."""
	road_ids = sorted(road_ids)
	for i, road_id in enumerate(road_ids):
		for other_id in road_ids[i + 1:]:
			graph.add_edge(road_id, other_id)


def depth_entropies(depth_counts):
	"""Entropy and relativised entropy of one node's depth distribution, as depthmapX 0.9.1 axial analysis.

	depth_counts[d]: nodes at d steps, depth_counts[0] = 1 (the node itself); k = sum = node count.
	entropy:             -sum p_d log2 p_d over d >= 1, p_d = depth_counts[d] / k (the node itself counted in k)
	relativised entropy: sum p_d log2(p_d / q_d), q_d = D^(d-1) e^-D / d!, D = mean depth = total depth / (k - 1)
	(checked against depthmapX output on every line of two drawings, radius n and 3; Turner 2001 writes
	q_d = D^d e^-D / d! with p_d over k - 1, depthmapX shifts both). A node that reaches no other: (0, 0).
	Returns (entropy, relativised entropy).
	"""
	k = sum(depth_counts)
	if k <= 1:
		return 0.0, 0.0
	mean_depth = sum(d * n for d, n in enumerate(depth_counts)) / (k - 1)
	entropy = relativised = 0.0
	for d in range(1, len(depth_counts)):
		if depth_counts[d] == 0:
			continue
		p = depth_counts[d] / k
		# log of q_d: D^(d-1) and d! themselves are too big for a number on graphs hundreds of steps deep
		log_q = (d - 1) * math.log(mean_depth) - mean_depth - math.lgamma(d + 1)
		entropy -= p * math.log2(p)
		relativised += p * (math.log(p) - log_q) / math.log(2)
	return entropy, relativised


def eigenvector_centrality(graph):
	"""Eigenvector centrality of every node: a node is central when its neighbours are central.

	The eigenvector of the largest eigenvalue of the adjacency, length 1, all values 0 or more. Solved
	directly (always converges, also on regular grids where repeated multiplication swings): dense for up
	to 200 nodes, sparse (largest eigenvalue only) above. A graph without edges has no such vector: every
	node gets 0. Returns {node: value}.
	"""
	nodes = list(graph.nodes)
	if graph.number_of_edges() == 0:
		return {node: 0.0 for node in nodes}
	import numpy as np
	adjacency = nx.to_scipy_sparse_array(graph, nodelist=nodes, dtype=float)
	if len(nodes) <= 200:
		_, vectors = np.linalg.eigh(adjacency.toarray())
		vector = vectors[:, -1]
	else:
		from scipy.sparse.linalg import eigsh
		_, vectors = eigsh(adjacency, k=1, which='LA')
		vector = vectors[:, 0]
	vector = np.abs(vector) / np.linalg.norm(vector)
	return {node: float(value) for node, value in zip(nodes, vector)}


def find_islands(graph):
	"""Split the road graph into connected groups.

	Returns {road id: info} where info has:
	  component_id   0 for the largest group (the main network), then 1, 2, ... by size
	  component_size number of roads in the group
	  is_island      True for every road outside the main network
	Groups of the same size are ordered by their lowest road id.
	"""
	components = sorted(nx.connected_components(graph), key=lambda group: (-len(group), min(group)))
	result = {}
	for component_id, group in enumerate(components):
		for road_id in group:
			result[road_id] = SimpleNamespace(
				component_id=component_id,
				component_size=len(group),
				is_island=component_id != 0)
	return result


# --- Buildings -----------------------------------------------------------------------

SAME_POINT = 1e-6  # metres; split points closer than this to a vertex or each other are the same point


def _distance_2d(a, b):
	return math.hypot(b.x() - a.x(), b.y() - a.y())


def _point_between(a, b, t):
	"""Point at fraction t from a to b, with Z when the line has Z."""
	x = a.x() + t * (b.x() - a.x())
	y = a.y() + t * (b.y() - a.y())
	if a.is3D():
		return QgsPoint(x, y, a.z() + t * (b.z() - a.z()))
	return QgsPoint(x, y)


def _cut_part(vertices, cuts):
	"""Cut one line part (list of QgsPoint) at distances along it.

	cuts: [(distance along, cut number)]. Returns (pieces as vertex lists, {cut number: QgsPoint used}).
	A cut at an end gives the end vertex and no split; a cut at a vertex splits there without a new vertex.
	"""
	along = [0.0]
	for a, b in zip(vertices, vertices[1:]):
		along.append(along[-1] + _distance_2d(a, b))
	length = along[-1]
	used = {}
	splits = []  # [(distance, QgsPoint)] in order along the line
	for distance, cut in sorted(cuts):
		if distance <= SAME_POINT:
			used[cut] = vertices[0]
			continue
		if distance >= length - SAME_POINT:
			used[cut] = vertices[-1]
			continue
		at_vertex = [i for i, d in enumerate(along) if abs(d - distance) <= SAME_POINT]
		if at_vertex:
			distance, point = along[at_vertex[0]], vertices[at_vertex[0]]
		else:
			k = max(i for i, d in enumerate(along) if d < distance)
			point = _point_between(vertices[k], vertices[k + 1], (distance - along[k]) / (along[k + 1] - along[k]))
		if splits and abs(splits[-1][0] - distance) <= SAME_POINT:
			used[cut] = splits[-1][1]
			continue
		splits.append((distance, point))
		used[cut] = point
	pieces, current, k = [], [vertices[0]], 1
	for distance, point in splits:
		while k < len(vertices) and along[k] < distance - SAME_POINT:
			current.append(vertices[k])
			k += 1
		current.append(point)
		pieces.append(current)
		current = [point]
		if k < len(vertices) and abs(along[k] - distance) <= SAME_POINT:
			k += 1
	current.extend(vertices[k:])
	pieces.append(current)
	return pieces, used


def split_line(geometry, points):
	"""Split a (multi)line geometry at points lying on it.

	Returns (pieces, used): pieces are geometries in order along the line, of the same
	single/multi type as the input; used[i] is the exact QgsPoint where points[i] meets
	the line (a split vertex, or the end vertex when the point is at an end).
	"""
	parts = [part.clone() for part in geometry.constParts()]
	part_geometries = [QgsGeometry(part.clone()) for part in parts]
	cuts_per_part = [[] for _ in parts]
	for cut, point in enumerate(points):
		point_geometry = QgsGeometry.fromPointXY(point)
		part = min(range(len(parts)), key=lambda i: part_geometries[i].distance(point_geometry))
		cuts_per_part[part].append((part_geometries[part].lineLocatePoint(point_geometry), cut))
	pieces, used, current = [], {}, []
	for part, cuts in zip(parts, cuts_per_part):
		vertices = [part.pointN(i) for i in range(part.numPoints())]
		part_pieces, part_used = _cut_part(vertices, cuts)
		used.update(part_used)
		current.append(part_pieces[0])
		for piece in part_pieces[1:]:
			pieces.append(current)
			current = [piece]
	pieces.append(current)
	result = []
	for piece in pieces:
		if geometry.isMultipart():
			multi = QgsMultiLineString()
			for vertices in piece:
				multi.addGeometry(QgsLineString(vertices))
			result.append(QgsGeometry(multi))
		else:
			result.append(QgsGeometry(QgsLineString(piece[0])))
	return result, [used[i] for i in range(len(points))]


def connect_buildings(roads, buildings, max_distance):
	"""Connect every building to its nearest road with the shortest possible line (an entrance).

	- at most one entrance per building, to the nearest road (first road on a tie)
	- no entrance when the nearest road is further than max_distance
	- no entrance when the building touches or overlaps a road (distance 0)
	- buildings whose entrance would be exactly the same line (attached buildings with the
	  same closest corner) share the first one's entrance instead of getting a copy
	- entrances only end on roads, never on another entrance
	- a road is split where an entrance meets it, unless that is at the road's end;
	  the first piece keeps the road id, other pieces and entrances get new ids
	- an entrance gets the road's Z value at the point where it meets the road

	Returns an object with:
	  roads                road features after splitting (unsplit roads are the input features)
	  entrances            entrance line features (same fields as the roads, attributes empty)
	  source_of_road       {road piece id: input road id}
	  building_of_entrance {entrance id: building id}
	  road_of_entrance     {entrance id: input road id}
	  not_connected        building ids with no road within max_distance
	  touching_road        building ids that touch or overlap a road
	  shared_entrance      {building id: entrance id} for buildings sharing another's entrance
	"""
	road_index = RoadIndex(roads)
	next_id = max((road.id() for road in roads), default=0) + 1
	cuts = {}  # road id -> [QgsPointXY where an entrance meets it]
	planned = []  # (building id, building side QgsPointXY, road id, cut number on that road)
	not_connected, touching_road = [], []
	first_with_line = {}  # (start x, y, end x, y) -> building id that got that entrance line
	shares_with = {}  # building id -> building id whose entrance it shares
	for building in buildings:
		shape = building.geometry()
		search_box = shape.boundingBox()
		search_box.grow(max_distance)
		nearest = None
		for road in road_index.near(search_box):
			line = shape.shortestLine(road.geometry())
			if nearest is None or line.length() < nearest[0]:
				nearest = (line.length(), road, line)
		if nearest is None or nearest[0] > max_distance:
			not_connected.append(building.id())
			continue
		length, road, line = nearest
		if length == 0:
			touching_road.append(building.id())
			continue
		ends = line.asPolyline()
		key = (round(ends[0].x(), 6), round(ends[0].y(), 6), round(ends[-1].x(), 6), round(ends[-1].y(), 6))
		if key in first_with_line:
			shares_with[building.id()] = first_with_line[key]
			continue
		first_with_line[key] = building.id()
		cuts.setdefault(road.id(), []).append(ends[-1])
		planned.append((building.id(), ends[0], road.id(), len(cuts[road.id()]) - 1))

	result_roads, source_of_road, meeting_point = [], {}, {}
	for road in roads:
		if road.id() not in cuts:
			result_roads.append(road)
			source_of_road[road.id()] = road.id()
			continue
		pieces, used = split_line(road.geometry(), cuts[road.id()])
		meeting_point[road.id()] = used
		if len(pieces) == 1:
			result_roads.append(road)
			source_of_road[road.id()] = road.id()
			continue
		for number, piece in enumerate(pieces):
			piece_feature = QgsFeature(road)
			if number > 0:
				piece_feature.setId(next_id)
				next_id += 1
			piece_feature.setGeometry(piece)
			result_roads.append(piece_feature)
			source_of_road[piece_feature.id()] = road.id()

	multi = bool(roads) and roads[0].geometry().isMultipart()
	fields = roads[0].fields() if roads else None
	entrances, building_of_entrance, road_of_entrance, entrance_of_building = [], {}, {}, {}
	for building_id, start, road_id, cut in planned:
		end = meeting_point[road_id][cut]
		begin = QgsPoint(start.x(), start.y(), end.z()) if end.is3D() else QgsPoint(start.x(), start.y())
		line = QgsLineString([begin, end])
		if multi:
			geometry = QgsMultiLineString()
			geometry.addGeometry(line)
		else:
			geometry = line
		entrance = QgsFeature(fields) if fields is not None else QgsFeature()
		entrance.setId(next_id)
		entrance.setGeometry(QgsGeometry(geometry))
		entrances.append(entrance)
		building_of_entrance[next_id] = building_id
		entrance_of_building[building_id] = next_id
		road_of_entrance[next_id] = road_id
		next_id += 1

	return SimpleNamespace(roads=result_roads, entrances=entrances, source_of_road=source_of_road,
		building_of_entrance=building_of_entrance, road_of_entrance=road_of_entrance,
		not_connected=not_connected, touching_road=touching_road,
		shared_entrance={b: entrance_of_building[first] for b, first in shares_with.items()})
