# -*- coding: utf-8 -*-
"""The GraphVDAnalytica Processing algorithm: its parameters, outputs, help and the steps of a run.

Copyright (C) 2026 Marius Ivaskevicius <frontonas@gmail.com>

This program is free software; you can redistribute it and/or modify it under the terms of the GNU General Public
License as published by the Free Software Foundation; either version 2 of the License, or (at your option) any later
version.
"""

from qgis.PyQt.QtCore import QCoreApplication, QVariant
import os
from os.path import join as opj
import logging
import math
import time
from contextlib import contextmanager
from html import escape
from types import SimpleNamespace
from qgis.core import (
	Qgis,
	QgsProcessing,
	QgsFeatureSink,
	QgsProcessingAlgorithm,
	QgsProcessingException,
	QgsFeatureRequest,
	QgsProcessingParameterFeatureSource,
	QgsProcessingParameterFeatureSink,
	QgsProcessingParameterExpression,
	QgsField,
	QgsFields,
	QgsGeometry,
	QgsPointXY,
	QgsFeature,
	QgsWkbTypes,
	QgsProcessingParameterBoolean,
	QgsProcessingParameterDistance,
	QgsProcessingParameterEnum,
	QgsProcessingParameterString,
	QgsExpression,
	QgsExpressionContextScope,
	QgsMessageLog)

import networkx as nx

from .vda_core import (
	BUILDING_ENTRANCE,
	HULL_CENTERS,
	GRAPH_NODE,
	RoadIndex,
	connect_buildings,
	find_crossings,
	find_islands,
	intersection_angle,
	is_single_point,
	service_area_start_points,
	shared_vertex_graph)
from .network_measures import network_measures, weak_points
from .ss_functions import ANGULAR_FORMULAS, STANDARD_FORMULAS, missing_fields
from .radii_formula import DEFAULT_RADII, rounds
from .turn_cost_service_area import TurnCostNetwork
from .segment_analysis import (
	IntersectionGraph,
	SegmentGraph,
	intersection_fields,
	intersection_measures,
	radius_fields,
	segment_measures,
	spread_from,
)

# Widget of the distance parameters: unit as plain text, nothing instead of <unknown>. A name, so running without a dialog loads no widgets.
DISTANCE_WIDGET = 'graphvdanalytica.distance_widget.DistanceWidgetWrapper'
# One row per radii formula, with a button to add more (a name, as above).
RADII_WIDGET = 'graphvdanalytica.radii_widget.RadiiWidgetWrapper'
# Parameters of older versions that the radii formulas replace.
REPLACED_PARAMETERS = ('RADII', 'TURN_COST_FORMULA', 'SERVICE_AREA_COST', 'WEIGHT')
# Options of RADIUS_RULE: the route on which the cost of a radii formula is counted in the segment analysis.
RADIUS_RULES = ['cheapest route', 'along the route (as depthmapX, Space Syntax OpenMapping; default)']
CHEAPEST_ROUTE = 0
ALONG_THE_ROUTE = 1
# Options of GRAPH_TYPE: what the nodes and links of the graph analysis are (one per run).
GRAPH_TYPES = [
	'segments: nodes = straight segments of street centrelines, links = the ends where they meet',
	'streets: nodes = street centrelines between intersections or junctions, links = the intersections',
	'intersections: nodes = intersections, links = the street segments between them',
	'buildings: nodes = buildings or other polygons, links = the streets connecting them (by entrances)',
	'roads: nodes = whole roads as drawn, links = where they cross or touch (whole network only)',
]
SEGMENTS_GRAPH, STREETS_GRAPH, INTERSECTIONS_GRAPH, BUILDINGS_GRAPH, ROADS_GRAPH = range(5)
LOG_TAG = 'GraphVDAnalytica'


def help_html():
	"""Text of the help panel in the Processing dialog (shortHelpString): what the algorithm does, every
	output and field, every option. Option names come from the option lists, so they cannot drift."""
	return '''
<p><b>GraphVDAnalytica</b> analyses a road network (line layer) as a graph: how deep, how integrated and how
much through-movement each part of the network has. You choose what the parts are: segments, streets,
intersections, buildings or whole roads. The measures follow space syntax theory and agree with depthmapX 0.9.1
and Space Syntax OpenMapping on test networks.</p>

<h3>Steps</h3>
<ul>
<li><b>Islands</b>: roads not connected to the main network (vertices closer than the network tolerance
join) are removed first and written to <i>Removed islands (roads not connected to the main network)</i>.</li>
<li><b>Buildings</b> (only with graph type buildings or hull centre building entrance): each building gets an
entrance line to its nearest road, at most the maximum entrance length; the road is split where the entrance
meets it.</li>
<li><b>Crossings</b>: where every road crosses or touches the others.</li>
<li><b>Graph analysis</b>: the roads become the graph of the chosen graph type and every node gets its
measures.</li>
<li><b>Service area hulls</b> (optional): from every node, everything reachable within the limits of a radii formula. The
area and perimeter of its convex hull, for every formula, are added to the node.</li>
<li><b>Formula</b> (optional): an expression evaluated for every node after all measures.</li>
</ul>

<h3>Radii formulas</h3>
<p>Every formula is one round of the graph analysis and of the hulls: which nodes count for a node, and how far its
service area reaches. A formula limits a route, e.g. <b>%(radii_example)s</b>. The variables are counted along the
route:</p>
<ul>
<li><b>d</b>: distance, in map units (in the graph analysis from middle to middle of the segments)</li>
<li><b>a</b>: turn angle, the degrees turned at crossroads: 0 straight on, 90 a right angle, 180 a U-turn</li>
<li><b>n</b>: number of crossroads passed (where 3 or more road segments meet; a bend is none)</li>
</ul>
<p>Limits are written with &lt;= or &lt; and can be joined: with <b>and</b> one route has to stay within both, with
<b>or</b> one of them is enough; brackets work as usual. Examples: d &lt;= 400 (400 m); n &lt; 10 (fewer than 10
crossroads); a &lt;= 180 (at most 180 degrees of turns); d &lt;= 1000 and n &lt;= 10; d &lt;= 400 or n &lt;= 2;
d + 30 * n &lt;= 1000 (a crossroad counts as 30 m); d + if(a &gt; 45, 100, 0) &lt;= 1000 (a sharp turn counts as 100 m);
d / 80 + n * 0.5 &lt;= 10 (minutes on foot, half a minute at every crossroad).</p>
<p>The whole network needs no formula: its measures are always calculated (rn), without hulls. With no formula at all
they are the only ones.</p>
<p>The + button adds a formula. The rounds are named after their limits: r1000, with two limits r1000_10; when the name is
taken, with a number (r1000_2). The log and the hulls layer say which formula each is. The costs of all crossroads
passed are added up, so if(a &gt; 45, ...) looks at one turn at a time; d and n can only be multiplied by a number. In
scripts and models the formulas are one text, separated by ; (default %(radii)s).</p>

<h3>Graph type</h3>
<p>One per run; it decides the nodes and links all measures are worked out on:</p>
<ul>
%(graph_types)s
</ul>
<p>Segments and streets: routes travel along them and turning costs the turn angle (90 degrees = 1).
Streets join consecutive segments until a junction (3 or more meet) or a dead end, also across the ends
of input roads; their turns are measured on the last straight part before the junction. Buildings join their
nearest road by an entrance and get the measures of their entrance segment; buildings with no entrance are left
out. Roads are counted whole, however many junctions they pass, as in axial analysis: every road crossed is one
step.</p>

<h3>Graph analysis: the layers</h3>
<ul>
<li><i>Graph analysis nodes</i>: one point per node with all its measures: the middle of a segment, street or
road, the intersection, or the entrance of the building: the point where its entrance line touches the polygon.</li>
<li><i>Graph analysis links</i>: one line per link. Where the links are streets, they are the streets:
intersections (<b>node_a</b> and <b>node_b</b>, the fid of the two nodes, <b>road_fid</b>, <b>length</b>, weak_point) and
buildings (every street segment and entrance: road_fid, length, <b>entrance</b>, and all values of the building nearest
along the streets, <b>node_fid</b>: they spread from all buildings at once and stop where they meet). Where nodes only
meet (segments, streets, roads), a straight line is made from node_a to node_b.</li>
<li><i>Graph analysis buildings (graph type buildings only)</i>: the connected buildings with their own
attributes and everything their node has.</li>
<li><i>Graph analysis street network (not for graph type buildings)</i>: the processed street network
(no islands), one line per segment, street or whole road, with the attributes of its road and everything its node has; for maps of
streets coloured by a measure. With graph type intersections every street is cut into two equal parts, and each part
has the values of the intersection it touches (<b>node_fid</b>).</li>
</ul>

<h3>Graph analysis: every graph type</h3>
<p>Measures of the graph (networkx), over its nodes and links; one link is one step, always the whole network
(rn):</p>
<ul>
<li><b>degree</b>: number of nodes it is linked to; <b>closeness</b>: (node count - 1) / total depth;
<b>eigenvector</b>: eigenvector centrality, high when the nodes it is linked to are central (length 1 over all
nodes)</li>
<li><b>td_rn</b>: total depth, the fewest steps to every other node; <b>nc_rn</b>: node count, nodes
reachable, itself included</li>
<li><b>entropy_rn</b>, <b>rel_entropy_rn</b>: entropy and relativised entropy of its depth distribution, as
depthmapX axial analysis</li>
<li><b>convexHullArea</b>, <b>convexHullPerimeter</b>: size of its service area hull, per radii formula
(convexHullArea_r1000 ...), when hulls are calculated; see Hull centre</li>
<li><b>ch_rn</b>: choice (betweenness), the shortest paths between pairs of other nodes that pass it (split when
tied); on intersections <b>ch_steps_rn</b></li>
<li><b>weak_point</b>: how many nodes are cut off from the rest of the network when this one is closed; 0 when all stay
connected. With graph type intersections the links, which are streets, have it too: the intersections cut off when the
street is closed</li>
<li><b>neighbourhood</b>: number of its group: nodes linked more to each other than to the rest (Louvain method), 1 is
the largest; colour the map by it. The log tells how clear the groups are (modularity, above about 0.3 is clear)</li>
<li><b>square_clustering</b>: share of the possible squares at this node that are there: 0 in trees with dead ends, higher
in grids; made for graph type intersections, in the other types every junction counts as squares too</li>
</ul>
<p>Segments and streets are linked where they share an end, intersections by the streets between them, roads where
they cross or touch. Buildings get the values of their entrance segment in the graph of segments.</p>

<h3>Graph analysis: segments, streets, buildings</h3>
<p>Segments and streets: <b>road_fid</b> (the road holding most of the length), <b>length</b>. Buildings:
<b>building_fid</b>, <b>entrance_fid</b>. Then for every radii formula (rn = whole network, r400 = the limit
400 ...):</p>
<ul>
<li><b>nc</b>: node count, segments in the radius; <b>atd</b>: angular total depth; <b>mtd</b>: metric
total depth; <b>ttd</b>: topological total depth (steps)</li>
<li><b>ach</b>: angular choice, ordered pairs of other segments whose angular shortest path passes it;
<b>ach_dmx</b>: the same counted as depthmapX 0.9.1 tulip does, to compare with its results (only for the whole network and formulas with one limit of d alone)</li>
<li><b>nach</b>: normalised choice log(ach + 1) / log(atd + 3); <b>nain</b>: normalised integration
nc^1.2 / atd</li>
</ul>
<p>The cost of a radii formula is counted on the %(rules)s.</p>

<h3>Graph analysis: intersections</h3>
<p>The degree counts the streets meeting there. Per radii formula: nc, ttd, mtd and <b>ch</b> (choice by metric
shortest paths, split when tied); an intersection is inside when its cheapest route stays within the limit. The first and
the last intersection of a route are not passed.</p>

<h3>Graph analysis: roads</h3>
<p>The input attributes, plus (measures of the whole network only, besides the hull
sizes):</p>
<ul>
<li><b>edges</b>: ids of the roads it crosses or touches; <b>turn_angles</b>: the smallest turn onto each
of them, 0 - 90 degrees</li>
<li><b>entrance</b>: true for building entrance lines; <b>source_fid</b>: the input road a road piece comes
from; <b>building_fid</b>: the building of an entrance</li>
</ul>

<h3>Other outputs</h3>
<ul>
<li><i>Removed islands (roads not connected to the main network)</i>: the input attributes, <b>component_id</b>
(which island group) and <b>component_size</b> (roads in it)</li>
<li><i>Output hulls layer</i>: one service area hull per node and radii formula: <b>node_fid</b>, <b>road_fid</b>,
<b>run</b> (r400, r1000 ..., as in the field names of the graph analysis), its <b>formula</b>, <b>area</b> and <b>perimeter</b>.
A flat hull (everything reached is on one line) is drawn as a very thin polygon; its area is 0 and its perimeter the length
of the line</li>
<li><i>Output intersection points layer</i>: one point per crossing, the two roads <b>fida</b> and
<b>fidb</b> and the <b>angle</b> between them in degrees (anticlockwise positive)</li>
<li><i>Hull origins</i>: the points where the service area of each hull starts, with its <b>node_fid</b> and
<b>road_fid</b> as in the hulls layer; several points for a hull that starts from several (all road vertices,
intersections). Written when hulls are calculated</li>
</ul>

<h3>Options</h3>
<ul>
<li>Hull centre, where each service area starts: %(centres)s. With graph node (the default) every node has its own
hulls, starting where its point is: the middle of a segment, street or road, the intersection, the entrance of the
building. Their sizes go to that node, can be used in the Formula (ss_hull_area() is the first formula,
ss_hull_area('r1000') or the field "convexHullArea_r1000" any of them) and go on to the street network, the buildings and the links between buildings.</li>
<li>The other hull centres make one hull per road, and the nodes on that road get its sizes. Intersections are on several
roads, so they get none. All road vertices starts one service
area from every vertex of the road at once (each vertex once, a stretch reached from two vertices counted
once). Intersections does the same from every point where the road crosses or touches another road; a road
meeting no other road starts at its middle. Building entrance needs the buildings layer.</li>
<li>Hulls: streets are cut where the limit runs out; a formula without d takes whole segments. No crossroad is counted
where the service area starts.</li>
</ul>

<h3>Formulas</h3>
<p>The Formula is worked out for every node of the graph, from its fields, and written to the
<i>Formula result field</i>. The list offers the standard formulas that fit the graph type (not the angular ones for roads): %(formulas)s;
then the fields. Picking a formula fills in its expression, which can be edited, and names the result field after
it. A formula that needs a field the graph type does not have stops the run before anything is calculated.</p>
<p>The functions in the <b>GraphVDAnalytica group</b> of every expression builder (Formula, field
calculator) turn the fields into indicators, e.g. ss_integration(ss_mean_depth(ss_total_depth(),
ss_node_count()), ss_node_count()), ss_nach(ach, atd), ss_nain(nc, atd), ss_entropy(). Each function's help
is shown in the expression builder.</p>
''' % {
		'radii': escape(DEFAULT_RADII),
		'radii_example': escape(DEFAULT_RADII.split('; ')[0]),
		'rules': ', or '.join(rule.split(' (')[0] for rule in RADIUS_RULES)
			+ ' the angular search follows (default)',
		'centres': ', '.join(HULL_CENTERS),
		'formulas': ', '.join(name for name, _, _ in STANDARD_FORMULAS + ANGULAR_FORMULAS),
		'graph_types': '\n'.join('<li>%s</li>' % option for option in GRAPH_TYPES),
	}


def setup_debug_log():
	"""Send debug messages to debug.log in the plugin folder, emptied at the start of each run."""
	formatter = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
	logfilename = opj(os.path.dirname(__file__), 'debug.log')
	logging.basicConfig(filename=logfilename, level=logging.DEBUG, format=formatter)
	if os.path.isfile(logfilename):
		with open(logfilename, 'w'):
			pass
	logging.info('-----o={ networkx version %s }=o-----', nx.__version__)


def log_progress(current, count):
	"""Log which road is being processed, to debug.log and the QGIS message log."""
	logging.debug('processing feature ' + str(current + 1) + ' of ' + str(count))
	QgsMessageLog.logMessage('processing feature: ' + str(current + 1) + ' of ' + str(count), level=Qgis.Info)


class StageTimer:
	"""Adds up how long each stage of a run takes, for the summary shown when the run finishes."""

	def __init__(self):
		self.seconds = {}  # stage name -> seconds, in the order the stages first ran
		self._started = time.perf_counter()

	@contextmanager
	def stage(self, name):
		start = time.perf_counter()
		try:
			yield
		finally:
			self.seconds[name] = self.seconds.get(name, 0.0) + time.perf_counter() - start

	def summary(self):
		parts = ['%s %.2f s' % (name, seconds) for name, seconds in self.seconds.items()]
		parts.append('total %.2f s' % (time.perf_counter() - self._started))
		return 'Time: ' + ', '.join(parts)


# --- Output layer fields -------------------------------------------------------

def hull_radii(radii):
	"""The rounds that get service area hulls: all but the whole network, whose hull is the same for every road."""
	return [radius for radius in radii if not radius.whole]


def hull_size_radii(graph_type, radii, calculate_hulls, hull_center):
	"""The rounds whose hull sizes the nodes have. A hull per road cannot be given to intersections: they are on several
	roads."""
	if not calculate_hulls or (graph_type == INTERSECTIONS_GRAPH and hull_center != GRAPH_NODE):
		return []
	return hull_radii(radii)


def add_hull_size_fields(fields, radii):
	"""convexHullArea_r400, convexHullPerimeter_r400 ... of every round with hulls."""
	for radius in radii:
		fields.append(QgsField('convexHullArea_' + radius.label, QVariant.Double))
		fields.append(QgsField('convexHullPerimeter_' + radius.label, QVariant.Double))


def road_output_fields(source_fields, formula_field=None, radii=()):
	"""Fields of the graph analysis output with graph type roads: the input road fields plus the calculated ones.

	turn_angles: for every road it crosses, the smallest turn onto it, 0 - 90 degrees ('[90.0, 45.0]')
	degree:    number of other roads this road touches or crosses (networkx graph degree)
	closeness: networkx closeness centrality in that graph
	eigenvector: eigenvector centrality in that graph: central when the roads it crosses are central
	           (largest eigenvector of the adjacency, length 1; 0 when no road crosses another)
	td_rn:    total depth: sum of the fewest steps to every other road (whole network)
	nc_rn:     node count: roads reachable, the road itself included (whole network)
	entropy_rn: entropy of the road's depth distribution (as depthmapX axial Entropy, whole network)
	rel_entropy_rn: relativised entropy (as depthmapX axial Relativised Entropy, whole network)
	ch_rn:    choice: shortest paths between pairs of other roads passing this road (split when tied)
	weak_point: roads cut off from the rest when this road is closed (0: none)
	neighbourhood: number of its group of roads linked more to each other than to the rest, 1 the largest
	square_clustering: share of the possible squares at this road that are there
	convexHullArea_r400, convexHullPerimeter_r400 ...: size of the service area hull of every radii formula
	formula_field (when given): result of the Formula parameter
	entrance:     true for lines added to connect a building to its nearest road
	source_fid:   input road a road (piece) comes from; empty for entrances
	building_fid: building an entrance belongs to; empty for roads
	"""
	fields = QgsFields(source_fields)
	fields.append(QgsField('edges', QVariant.String))
	fields.append(QgsField('turn_angles', QVariant.String))
	add_hull_size_fields(fields, hull_radii(radii))
	fields.append(QgsField('degree', QVariant.Int))
	fields.append(QgsField('closeness', QVariant.Double))
	fields.append(QgsField('eigenvector', QVariant.Double))
	fields.append(QgsField('td_rn', QVariant.Int))
	fields.append(QgsField('nc_rn', QVariant.Int))
	fields.append(QgsField('entropy_rn', QVariant.Double))
	fields.append(QgsField('rel_entropy_rn', QVariant.Double))
	fields.append(QgsField('ch_rn', QVariant.Double))
	fields.append(QgsField('weak_point', QVariant.Int))
	fields.append(QgsField('neighbourhood', QVariant.Int))
	fields.append(QgsField('square_clustering', QVariant.Double))
	fields.append(QgsField('entrance', QVariant.Bool))
	fields.append(QgsField('source_fid', QVariant.Int))
	fields.append(QgsField('building_fid', QVariant.Int))
	if formula_field:
		fields.append(QgsField(formula_field, QVariant.Double))
	return fields


def island_fields(source_fields):
	"""Fields of the islands output: the input road fields plus which island group the road is in."""
	fields = QgsFields(source_fields)
	fields.append(QgsField('component_id', QVariant.Int))
	fields.append(QgsField('component_size', QVariant.Int))
	return fields


def segment_fields(radii):
	"""Fields of the segments output: which road the segment is on, its length,
	then the measures of every round (see segment_analysis.py)."""
	fields = QgsFields()
	fields.append(QgsField('fid', QVariant.Int))
	fields.append(QgsField('road_fid', QVariant.Int))
	fields.append(QgsField('length', QVariant.Double))
	for radius in radii:
		for name in radius_fields(radius):
			fields.append(QgsField(name, QVariant.Int if name.startswith('nc_') else QVariant.Double))
	return fields


def intersection_node_fields(radii):
	"""Fields of the graph analysis output with graph type intersections: streets meeting there (degree),
	then nc, ttd, mtd, ch of every radius (see segment_analysis.intersection_measures)."""
	fields = QgsFields()
	fields.append(QgsField('fid', QVariant.Int))
	fields.append(QgsField('degree', QVariant.Int))
	for radius in radii:
		for name in intersection_fields(radius):
			fields.append(QgsField(name, QVariant.Int if name[:3] in ('nc_', 'ttd') else QVariant.Double))
	return fields


def building_node_fields(radii):
	"""Fields of the graph analysis output with graph type buildings: the building, its entrance, then the segment measures of the entrance for every radius."""
	fields = QgsFields()
	fields.append(QgsField('fid', QVariant.Int))
	fields.append(QgsField('building_fid', QVariant.Int))
	fields.append(QgsField('entrance_fid', QVariant.Int))
	for radius in radii:
		for name in radius_fields(radius):
			fields.append(QgsField(name, QVariant.Int if name.startswith('nc_') else QVariant.Double))
	return fields


# Fields of the networkx measures of a node (see road_output_fields) on graph types other than roads:
# (field, type, measure in network_measures.py).
NETWORKX_FIELDS = [('degree', QVariant.Int, 'degree'), ('closeness', QVariant.Double, 'closeness'),
	('eigenvector', QVariant.Double, 'eigenvector'), ('td_rn', QVariant.Int, 'total_depth'),
	('nc_rn', QVariant.Int, 'node_count'), ('entropy_rn', QVariant.Double, 'entropy'),
	('rel_entropy_rn', QVariant.Double, 'relativised_entropy'), ('ch_rn', QVariant.Double, 'choice'),
	('weak_point', QVariant.Int, 'weak_point'), ('neighbourhood', QVariant.Int, 'neighbourhood'),
	('square_clustering', QVariant.Double, 'square_clustering')]


def networkx_fields(graph_type):
	"""The networkx measures written for this graph type (not roads). Intersections have choice by metric
	shortest paths in ch_rn, so choice by steps is ch_steps_rn there."""
	if graph_type == INTERSECTIONS_GRAPH:
		return [('ch_steps_rn' if name == 'ch_rn' else name, kind, measure) for name, kind, measure in NETWORKX_FIELDS]
	return NETWORKX_FIELDS


def analysis_fields(graph_type, source_fields, radii, formula_field=None, hulls=None):
	"""Fields of the graph analysis output for this graph type; the Formula result, if any, comes last.
	hulls: the rounds whose hull sizes the nodes have (hull_size_radii); by default every one with a limit."""
	hulls = hull_radii(radii) if hulls is None else hulls
	if graph_type == ROADS_GRAPH:
		return road_output_fields(source_fields, formula_field, hulls)
	if graph_type == INTERSECTIONS_GRAPH:
		fields = intersection_node_fields(radii)
	elif graph_type == BUILDINGS_GRAPH:
		fields = building_node_fields(radii)
	else:
		fields = segment_fields(radii)
	for name, kind, _ in networkx_fields(graph_type):
		if fields.indexOf(name) < 0:  # nc_rn and the degree of intersections are there already
			fields.append(QgsField(name, kind))
	add_hull_size_fields(fields, hulls)
	if formula_field:
		fields.append(QgsField(formula_field, QVariant.Double))
	return fields


def link_fields(graph_type, node_fields):
	"""Fields of the links output. node_a, node_b: fid of the nodes it joins. Links that are streets have the road
	(holding most of the length), their length and the intersections cut off when the street is closed; with graph type buildings they join many buildings, so they have
	the fields of one building instead, the nearest (see write_building_links)."""
	if graph_type == BUILDINGS_GRAPH:
		return part_fields(node_fields, ('entrance', QVariant.Bool))
	fields = QgsFields()
	names = ['fid', 'node_a', 'node_b']
	if graph_type == INTERSECTIONS_GRAPH:
		names += ['road_fid', 'length', 'weak_point']
	for name in names:
		fields.append(QgsField(name, QVariant.Double if name == 'length' else QVariant.Int))
	return fields


def source_and_node_fields(source_fields, node_fields):
	"""Fields of the buildings and street network outputs: the attributes of the building or road, then all fields of
	its node. An attribute named as a field of the node is left out."""
	taken = {name.lower() for name in node_fields.names()}
	fields = QgsFields()
	for field in source_fields:
		if field.name().lower() not in taken:
			fields.append(field)
	for field in node_fields:
		fields.append(field)
	return fields


def part_fields(node_fields, *more):
	"""Fields of a part of a street that has the values of a node: the node, the road, the length of the part, more
	(name, type), then all fields of the node."""
	fields = QgsFields()
	taken = {name.lower() for name in node_fields.names()}
	for name, kind in (('node_fid', QVariant.Int), ('road_fid', QVariant.Int), ('length', QVariant.Double)) + more:
		if name not in taken:  # the Formula result may have this name
			fields.append(QgsField(name, kind))
	for field in node_fields:
		fields.append(field)
	return fields


def half_street_fields(source_fields, node_fields):
	"""Fields of the street network output with graph type intersections: the attributes of the road, then those of
	the part and of the intersection it touches."""
	return source_and_node_fields(source_fields, part_fields(node_fields))


def hull_fields():
	"""Fields of the hulls output: the node (with hull centre graph node) and the road, the run (round) the hull belongs
	to (r400 ...), its radii formula and its size. A node or road has a hull per formula, so fid is a number of its own."""
	fields = QgsFields()
	fields.append(QgsField('fid', QVariant.Int))
	fields.append(QgsField('node_fid', QVariant.Int))
	fields.append(QgsField('road_fid', QVariant.Int))
	fields.append(QgsField('run', QVariant.String))
	fields.append(QgsField('formula', QVariant.String))
	fields.append(QgsField('area', QVariant.Double))
	fields.append(QgsField('perimeter', QVariant.Double))
	return fields


def hull_origin_fields():
	"""Fields of the hull origins output: the node (with hull centre graph node) and the road, as in hull_fields."""
	fields = QgsFields()
	for name in ('fid', 'node_fid', 'road_fid'):
		fields.append(QgsField(name, QVariant.Int))
	return fields


def point_fields():
	"""Fields of the intersection points output."""
	fields = QgsFields()
	fields.append(QgsField('fid', QVariant.Int))
	fields.append(QgsField('fida', QVariant.Int))
	fields.append(QgsField('fidb', QVariant.Int))
	fields.append(QgsField('angle', QVariant.Double))
	return fields


# --- Islands -------------------------------------------------------------------------

def split_off_islands(features, tolerance):
	"""Split roads into the main network and islands (groups not connected to it).

	Returns (main_roads, island_roads, island_info) where island_info is
	{road id: info with component_id and component_size} from vda_core.find_islands.
	"""
	info = find_islands(shared_vertex_graph(features, tolerance))
	main_roads = [f for f in features if not info[f.id()].is_island]
	island_roads = [f for f in features if info[f.id()].is_island]
	return main_roads, island_roads, info


# --- Buildings ----------------------------------------------------------------------

def no_buildings(roads):
	"""Same shape of result as vda_core.connect_buildings, for when buildings are not used."""
	return SimpleNamespace(roads=roads, entrances=[], source_of_road={road.id(): road.id() for road in roads},
		building_of_entrance={}, road_of_entrance={}, not_connected=[], touching_road=[], shared_entrance={})


def read_buildings(source, crs, context):
	"""All buildings, in the CRS of the roads."""
	request = QgsFeatureRequest()
	request.setDestinationCrs(crs, context.transformContext())
	return list(source.getFeatures(request))


# --- Service area ----------------------------------------------------------------

FLAT_HULL_WIDTH = 0.001  # of its length


class Hulls:
	"""Makes the service area hulls and writes them. write_to: (hulls sink, its fields); origins: (hull origins sink, its
	fields), or None when they are not wanted."""

	def __init__(self, network, radii, write_to, origins):
		self.network, self.radii, self.write_to, self.origins = network, radii, write_to, origins
		self.written = self.origins_written = self.flat = 0

	def start_at(self, start_points):
		"""{run (name of the round): hull} of one service area (from all start_points at once) per radii formula."""
		return {radius.label: self.network.hull(start_points, radius) for radius in self.radii}

	def write(self, hulls, start_points, road_id, node_fid=None):
		"""Write the hulls of one start_at, and its start points once."""
		for radius in self.radii:
			self.written += 1
			self.flat += hulls[radius.label].type() == QgsWkbTypes.LineGeometry
			write_hull(*self.write_to, self.written, road_id, radius, hulls[radius.label], node_fid)
		if self.origins is not None:
			for point in start_points:
				self.origins_written += 1
				write_hull_origin(*self.origins, self.origins_written, point, road_id, node_fid)

	def flat_text(self):
		"""Line for the log about the flat hulls."""
		return ('Flat hulls (everything reached is on one line), written as very thin polygons with area 0: %d of %d' %
			(self.flat, self.written))

	def sizes(self, hulls, count):
		"""{field: [value of node 0, 1, ...]}, for the writers of the graph analysis. hulls: {node: its start_at}."""
		columns = {}
		for radius in self.radii:
			of_node = [hulls[i][radius.label] if i in hulls else None for i in range(count)]
			columns['convexHullArea_' + radius.label] = [hull and hull.area() for hull in of_node]
			columns['convexHullPerimeter_' + radius.label] = [hull and hull.length() for hull in of_node]
		return columns


# --- Formula ---------------------------------------------------------------------------

def prepare_formula(text, field_name, output_fields, expression_context):
	"""Check the Formula and get it ready to evaluate on every node of the graph analysis.

	Stops the run (QgsProcessingException) when the formula does not parse or needs a field that is not
	in output_fields, or the result field name is empty or already used by an output field.
	"""
	expression = QgsExpression(text)
	if expression.hasParserError():
		raise QgsProcessingException('Formula does not parse: ' + expression.parserErrorString())
	if not field_name:
		raise QgsProcessingException('Formula result field needs a name.')
	if field_name.lower() in (name.lower() for name in output_fields.names()):
		raise QgsProcessingException('Formula result field "%s" is already a field of the output; '
			'choose another name.' % field_name)
	missing = missing_fields(text, output_fields.names())
	if missing:
		raise QgsProcessingException('Formula needs %s, which this graph type, with these radii formulas, does not '
			'have.%s Its fields: %s' % (', '.join('"%s"' % name for name in missing),
			' Hull sizes need service area hulls, for intersections with hull centre graph node.'
			if any(name.lower().startswith('convexhull') for name in missing) else '', ', '.join(output_fields.names())))
	expression.prepare(expression_context)
	return SimpleNamespace(expression=expression, context=expression_context, field=field_name,
		count=0, no_number=0, first_error=None)


def evaluate_formula(formula, feature):
	"""Formula result for one node as a number, or None (counted in formula.no_number)."""
	formula.count += 1
	formula.context.setFeature(feature)
	value = formula.expression.evaluate(formula.context)
	if formula.expression.hasEvalError():
		formula.no_number += 1
		formula.first_error = formula.first_error or formula.expression.evalErrorString()
		return None
	if value is None or str(value) == 'NULL':
		formula.no_number += 1
		return None
	try:
		return float(value)
	except (TypeError, ValueError):
		formula.no_number += 1
		formula.first_error = formula.first_error or 'not a number: %r' % (value,)
		return None


def networkx_columns(graph_type, measures, count):
	"""{field: [value of node 0, 1, ...]} of the networkx measures, for the writers of the graph analysis."""
	return {name: [getattr(measures, measure)[i] for i in range(count)]
		for name, _, measure in networkx_fields(graph_type)}


def structure_text(measures):
	"""Line for the log about the weak points and neighbourhoods."""
	weak = [value for value in measures.weak_point.values() if value]
	return 'Weak points: %d of %d nodes, closing the worst cuts off %d; neighbourhoods: %d, modularity %.2f' % (
		len(weak), len(measures.weak_point), max(weak, default=0), len(set(measures.neighbourhood.values())), measures.modularity)


def set_measures(out, fields, measures, i):
	"""Set the measures ({field: values}) of node i. Undefined values stay empty, whole numbers are rounded."""
	for name, values in measures.items():
		value = values[i]
		if value is not None and math.isfinite(value):
			column = fields.indexOf(name)
			out.setAttribute(column, int(round(value)) if fields.at(column).type() == QVariant.Int else float(value))


def node_point(geometry):
	"""Point that stands for a node: the middle of a line measured along it, or the point itself. (A building is held
	by its entrance, see write_building_nodes.)"""
	point = geometry
	if geometry.type() == QgsWkbTypes.LineGeometry:
		point = geometry.interpolate(geometry.length() / 2.0)
		if point.isNull():
			point = geometry.centroid()
	return QgsGeometry.fromPointXY(point.asPoint())  # without Z


def add_node(sink, out, formula, point=None):
	"""Write one node of the graph analysis as a point (geometry; by default its node_point) and return the point. out
	has the line or polygon of the node: the Formula sees that, and it comes last, so it may use every other field."""
	if formula is not None:
		out.setAttribute(out.fields().indexOf(formula.field), evaluate_formula(formula, out))
	point = point or node_point(out.geometry())
	out.setGeometry(point)
	sink.addFeature(out, QgsFeatureSink.FastInsert)
	return point.asPoint()


def write_source_and_node(sink, fields, geometry, source, node):
	"""Write what a node stands for (a building, a street): its geometry, the attributes of source, then those of
	the node, which win when a name is in both."""
	out = QgsFeature(fields)
	out.setGeometry(geometry)
	for feature in (source, node):
		for name in feature.fields().names():
			if fields.indexOf(name) >= 0:
				out.setAttribute(fields.indexOf(name), feature[name])
	sink.addFeature(out, QgsFeatureSink.FastInsert)


# --- Links of the graph analysis -----------------------------------------------------------

def write_link(sink, fields, number, geometry, **values):
	out = QgsFeature(fields)
	out.setGeometry(geometry)
	out.setAttribute(fields.indexOf('fid'), number)
	for name, value in values.items():
		out.setAttribute(fields.indexOf(name), value)
	sink.addFeature(out, QgsFeatureSink.FastInsert)


def write_generated_links(sink, fields, pairs, points):
	"""Links that are only a meeting point (segments, streets, roads): a straight line between the two nodes.
	pairs: (fid, fid) of the nodes; points: {fid: point of the node}."""
	for number, (a, b) in enumerate(sorted((min(pair), max(pair)) for pair in pairs), 1):
		write_link(sink, fields, number, QgsGeometry.fromPolylineXY([points[a], points[b]]), node_a=a, node_b=b)


def write_street_links(sink, fields, graph):
	"""Links between intersections: the streets."""
	weak = weak_points(graph.count, [(a, b) for a, b, _ in graph.links])[1]
	for i, (a, b, length) in enumerate(graph.links):
		write_link(sink, fields, i + 1, graph.link_geometry(i), node_a=a + 1, node_b=b + 1,
			road_fid=graph.link_road[i], length=float(length), weak_point=weak[i])


def write_part(sink, fields, number, geometry, node, values):
	"""Write a part of a street with the values of a node (a feature, or None). values: its own ones; the node wins
	when a name is in both, except fid, which is number."""
	values = dict(values)
	if node is not None:
		values['node_fid'] = node['fid']
		values.update((name, node[name]) for name in node.fields().names())
	values['fid'] = number
	out = QgsFeature(fields)
	out.setGeometry(geometry)
	for name, value in values.items():
		if fields.indexOf(name) >= 0:
			out.setAttribute(fields.indexOf(name), value)
	sink.addFeature(out, QgsFeatureSink.FastInsert)


def write_building_links(sink, fields, graph, connection, nodes):
	"""Links between buildings: every street segment and entrance, with the values of the building nearest along the
	streets (see segment_analysis.spread_from). nodes: {entrance segment: the node of its building}."""
	filled = spread_from(graph, list(nodes))
	for i in range(graph.count):
		write_part(sink, fields, i + 1, graph.segment_geometry(i), nodes.get(filled[i]), {'road_fid': graph.road_id[i],
			'length': float(graph.length[i]), 'entrance': graph.road_id[i] in connection.building_of_entrance})


# --- Segment analysis --------------------------------------------------------------------

def write_segments(sink, fields, graph, measures, formula=None, line_sink=None, line_fields=None,
		roads_by_id=None):
	"""Write every segment with its road, length and measures: a point, and when there is a line_sink also
	its line with the attributes of its road. Undefined values stay empty.
	Returns {fid: point of the node}."""
	points = {}
	for i in range(graph.count):
		out = QgsFeature(fields)
		out.setGeometry(graph.segment_geometry(i))
		out.setAttribute(fields.indexOf('fid'), i + 1)
		out.setAttribute(fields.indexOf('road_fid'), graph.road_id[i])
		out.setAttribute(fields.indexOf('length'), float(graph.length[i]))
		set_measures(out, fields, measures, i)
		points[i + 1] = add_node(sink, out, formula)
		if line_sink is not None:
			write_source_and_node(line_sink, line_fields, graph.segment_geometry(i), roads_by_id[graph.road_id[i]], out)
	return points


def write_intersections(sink, fields, graph, measures, formula=None):
	"""Write every intersection as a point with its measures. Returns the features."""
	nodes = []
	for i in range(graph.count):
		out = QgsFeature(fields)
		out.setGeometry(graph.point_geometry(i))
		out.setAttribute(fields.indexOf('fid'), i + 1)
		set_measures(out, fields, measures, i)
		add_node(sink, out, formula)
		nodes.append(out)
	return nodes


def write_half_streets(sink, fields, graph, nodes, roads_by_id):
	"""Street network with graph type intersections: every street cut into two equal parts, each with the values of
	the intersection it touches and the attributes of the road."""
	number = 0
	for i, (a, b, _) in enumerate(graph.links):
		road = roads_by_id[graph.link_road[i]]
		for node, geometry in zip((a, b), graph.link_halves(i)):
			number += 1
			values = {name: road[name] for name in road.fields().names()}
			values.update(road_fid=road.id(), length=geometry.length())
			write_part(sink, fields, number, geometry, nodes[node], values)


def entrance_of_buildings(connection):
	"""{building id: entrance id} for every connected building, sharing ones included."""
	entrances = {building: entrance for entrance, building in connection.building_of_entrance.items()}
	entrances.update(connection.shared_entrance)
	return entrances


def entrance_points(connection):
	"""{entrance id: point where it touches its building}; an entrance is drawn from the building to the road."""
	return {line.id(): QgsGeometry.fromPointXY(QgsPointXY(line.geometry().vertexAt(0))) for line in connection.entrances}


def building_nodes(buildings, connection, graph):
	"""The nodes of graph type buildings: [(fid, building, entrance id, entrance segment)] of every connected building."""
	segment_of_road = {}
	for i, road_id in enumerate(graph.road_id):
		segment_of_road.setdefault(road_id, i)
	entrances = entrance_of_buildings(connection)
	return [(number, building, entrances[building.id()], segment_of_road[entrances[building.id()]])
		for number, building in enumerate(buildings, 1) if entrances.get(building.id()) in segment_of_road]


def write_building_nodes(sink, fields, buildings, connection, graph, measures, formula=None,
		polygon_sink=None, polygon_fields=None):
	"""Write every connected building with the measures of its entrance segment: the point where the entrance
	touches the building, and when there is a polygon_sink also the building itself with its own attributes. Not
	connected buildings are left out. buildings: building_nodes.
	Returns {entrance segment: node}, the node of the first building of each entrance."""
	nodes = {}
	entrance_point = entrance_points(connection)
	for number, building, entrance, i in buildings:
		out = QgsFeature(fields)
		out.setGeometry(building.geometry())
		out.setAttribute(fields.indexOf('fid'), number)
		out.setAttribute(fields.indexOf('building_fid'), building.id())
		out.setAttribute(fields.indexOf('entrance_fid'), entrance)
		set_measures(out, fields, measures, i)
		add_node(sink, out, formula, entrance_point[entrance])
		nodes.setdefault(i, out)
		if polygon_sink is not None:
			write_source_and_node(polygon_sink, polygon_fields, building.geometry(), building, out)
	return nodes


# --- Writing to output layers ------------------------------------------------------

def write_islands(sink, fields, island_roads, island_info):
	"""Write the removed island roads with all their input attributes and their island group."""
	for road in island_roads:
		out = QgsFeature(fields)
		out.setGeometry(road.geometry())
		for name in road.fields().names():
			out.setAttribute(fields.indexOf(name), road[name])
		out.setAttribute(fields.indexOf('component_id'), island_info[road.id()].component_id)
		out.setAttribute(fields.indexOf('component_size'), island_info[road.id()].component_size)
		sink.addFeature(out, QgsFeatureSink.FastInsert)


def polygon_of_hull(hull):
	"""The hull as the hulls layer (polygons) takes it. A flat hull, a line, becomes a rectangle a thousandth of its length
	wide: a valid polygon, seen as a line on the map. A single point has no shape."""
	if hull.type() == QgsWkbTypes.PolygonGeometry:
		return hull
	if hull.type() != QgsWkbTypes.LineGeometry or not hull.length():
		return QgsGeometry()
	points = hull.asPolyline()
	(x1, y1), (x2, y2) = points[0], points[-1]
	across_x, across_y = (y1 - y2) * FLAT_HULL_WIDTH / 2, (x2 - x1) * FLAT_HULL_WIDTH / 2
	return QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in (
		(x1 - across_x, y1 - across_y), (x2 - across_x, y2 - across_y), (x2 + across_x, y2 + across_y),
		(x1 + across_x, y1 + across_y), (x1 - across_x, y1 - across_y))]])


def write_hull(sink, fields, number, road_id, radius, hull, node_fid=None):
	"""Write one service area hull with its node (when it has one) and road, its run (name of the round) and radii formula, area and
	perimeter (of a flat hull those of the line: 0 and its length)."""
	feature = QgsFeature(fields)
	feature.setGeometry(polygon_of_hull(hull))
	feature.setAttribute(fields.indexOf('fid'), number)
	if node_fid is not None:
		feature.setAttribute(fields.indexOf('node_fid'), node_fid)
	feature.setAttribute(fields.indexOf('road_fid'), road_id)
	feature.setAttribute(fields.indexOf('run'), radius.label)
	feature.setAttribute(fields.indexOf('formula'), radius.text)
	feature.setAttribute(fields.indexOf('area'), hull.area())
	feature.setAttribute(fields.indexOf('perimeter'), hull.length())
	sink.addFeature(feature, QgsFeatureSink.FastInsert)


def write_hull_origin(sink, fields, number, point, road_id, node_fid=None):
	"""Write a start point of a service area with the node (when it has one) and the road of its hull."""
	feature = QgsFeature(fields)
	feature.setGeometry(QgsGeometry.fromPointXY(point.asPoint()))  # without Z
	for name, value in (('fid', number), ('node_fid', node_fid), ('road_fid', road_id)):
		if value is not None:
			feature.setAttribute(fields.indexOf(name), value)
	sink.addFeature(feature, QgsFeatureSink.FastInsert)


def write_intersection_point(sink, fields, number, road_a_id, road_b_id, crossing, angle):
	"""Write one crossing point: running number, the two road ids and the angle between them."""
	feature = QgsFeature(fields)
	feature.setGeometry(crossing)
	feature.setAttribute(fields.indexOf('fid'), number)
	feature.setAttribute(fields.indexOf('fida'), road_a_id)
	feature.setAttribute(fields.indexOf('fidb'), road_b_id)
	feature.setAttribute(fields.indexOf('angle'), angle)
	sink.addFeature(feature, QgsFeatureSink.FastInsert)


def write_output_roads(sink, fields, features, edges, measures, hulls, connection, feedback, formula=None,
		line_sink=None):
	"""Write every road and entrance with the roads it crosses (edges), its graph measures and hull size,
	and the Formula result when a formula is given: a point, and when there is a line_sink also the road itself with
	the same fields.

	measures: degree, closeness, eigenvector, total_depth, node_count, entropy, relativised_entropy, choice,
	weak_point, neighbourhood, square_clustering, as {road id: value}.

	Input fields are copied: a road piece keeps the values of the input road it was split from.
	Entrances have no input road, so their input fields stay empty. fid is the road's id in this run.
	Returns {fid: point of the node}.
	"""
	points = {}
	for feature in features:
		if feedback.isCanceled():
			break
		road_id = feature.id()
		out = QgsFeature(fields)
		out.setGeometry(feature.geometry())
		for name in feature.fields().names():
			out.setAttribute(fields.indexOf(name), feature[name])
		out.setAttribute(fields.indexOf('fid'), road_id)
		out.setAttribute(fields.indexOf('edges'), str(edges[road_id]))
		out.setAttribute(fields.indexOf('turn_angles'), str(measures.turn_angles.get(road_id, [])))
		out.setAttribute(fields.indexOf('degree'), measures.degree[road_id])
		out.setAttribute(fields.indexOf('closeness'), measures.closeness[road_id])
		out.setAttribute(fields.indexOf('eigenvector'), measures.eigenvector[road_id])
		out.setAttribute(fields.indexOf('td_rn'), measures.total_depth[road_id])
		out.setAttribute(fields.indexOf('nc_rn'), measures.node_count[road_id])
		out.setAttribute(fields.indexOf('entropy_rn'), measures.entropy[road_id])
		out.setAttribute(fields.indexOf('rel_entropy_rn'), measures.relativised_entropy[road_id])
		out.setAttribute(fields.indexOf('ch_rn'), measures.choice[road_id])
		for name in ('weak_point', 'neighbourhood', 'square_clustering'):
			out.setAttribute(fields.indexOf(name), getattr(measures, name)[road_id])
		is_entrance = road_id in connection.building_of_entrance
		out.setAttribute(fields.indexOf('entrance'), is_entrance)
		if is_entrance:
			out.setAttribute(fields.indexOf('building_fid'), connection.building_of_entrance[road_id])
		else:
			out.setAttribute(fields.indexOf('source_fid'), connection.source_of_road[road_id])
		for run, hull in hulls.get(road_id, {}).items():
			out.setAttribute(fields.indexOf('convexHullArea_' + run), hull.area())
			out.setAttribute(fields.indexOf('convexHullPerimeter_' + run), hull.length())
		points[road_id] = add_node(sink, out, formula)
		if line_sink is not None:
			out.setGeometry(feature.geometry())
			line_sink.addFeature(out, QgsFeatureSink.FastInsert)
	return points


class GraphVDAnalyticaAlgorithm(QgsProcessingAlgorithm):
	"""
	Space syntax analysis of a road network (line layer).

	First it removes islands: groups of roads not connected to the main network.
	They go to their own output and are left out of everything that follows.
	With the hull centre building entrance it then connects each building to its nearest
	road with a short entrance line, splitting the road where the entrance meets it.
	For every remaining road it finds the roads it crosses. Optionally it also builds a
	service area from each road and stores the convex hull of that service area (area and
	perimeter); with building entrance only entrances get one, starting at the building.
	Then it builds the graph of the chosen graph type (segments, streets, intersections,
	buildings or whole roads) and writes the measures of its nodes to one output.
	"""

	# Parameter and output names, used when calling the algorithm from code.
	INPUT = 'INPUT'
	TOGGLE_CALCULATE_HULLS='TOGGLE_CALCULATE_HULLS'
	ENUM_HULL_CENTER='ENUM_HULL_CENTER'
	OUTPUT_HULLS = 'OUTPUT_HULLS'
	OUTPUT_INTERSECTION_POINTS = 'OUTPUT_INTERSECTION_POINTS'
	TOGGLE_CALCULATE_ON_SURFACE_POINTS='TOGGLE_CALCULATE_ON_SURFACE_POINTS'
	OUTPUT_ON_SURFACE_POINTS = 'OUTPUT_ON_SURFACE_POINTS'
	NETWORK_TOLERANCE = 'NETWORK_TOLERANCE'
	OUTPUT_ISLANDS = 'OUTPUT_ISLANDS'
	BUILDINGS = 'BUILDINGS'
	ENTRANCE_MAX_DISTANCE = 'ENTRANCE_MAX_DISTANCE'
	FORMULA = 'FORMULA'
	FORMULA_FIELD = 'FORMULA_FIELD'
	GRAPH_TYPE = 'GRAPH_TYPE'
	RADII_FORMULA = 'RADII_FORMULA'
	RADIUS_RULE = 'RADIUS_RULE'
	OUTPUT_SEGMENTS = 'OUTPUT_SEGMENTS'  # the nodes of every graph type; the name stays for models and scripts
	OUTPUT_LINKS = 'OUTPUT_LINKS'
	OUTPUT_BUILDINGS = 'OUTPUT_BUILDINGS'
	OUTPUT_STREETS = 'OUTPUT_STREETS'

	def initAlgorithm(self, config):
		"""Define the inputs and outputs of the algorithm."""
		self.addParameter(
			QgsProcessingParameterFeatureSource(
				self.INPUT,
				self.tr('Input street network'),
				[QgsProcessing.TypeVectorLine]
			)
		)
		distance = QgsProcessingParameterDistance(
			self.NETWORK_TOLERANCE,
			self.tr('Network tolerance (roads connect where vertices are this close)'),
			defaultValue=0.0,
			parentParameterName=self.INPUT,
			minValue=0.0
		)
		distance.setMetadata({'widget_wrapper': {'class': DISTANCE_WIDGET}})
		self.addParameter(distance)
		self.addParameter(
			QgsProcessingParameterEnum(
				self.GRAPH_TYPE,
				self.tr('Graph type: what the nodes and links are'),
				options=GRAPH_TYPES,
				allowMultiple=False,
				defaultValue=SEGMENTS_GRAPH
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSource(
				self.BUILDINGS,
				self.tr('Buildings (used with graph type buildings or hull centre building entrance)'),
				[QgsProcessing.TypeVectorPolygon],
				optional=True
			)
		)
		distance = QgsProcessingParameterDistance(
			self.ENTRANCE_MAX_DISTANCE,
			self.tr('Maximum entrance length (buildings further from a road get no entrance)'),
			defaultValue=50.0,
			parentParameterName=self.INPUT,
			minValue=0.0
		)
		distance.setMetadata({'widget_wrapper': {'class': DISTANCE_WIDGET}})
		self.addParameter(distance)
		radii = QgsProcessingParameterString(
			self.RADII_FORMULA,
			self.tr('Radii formulas, one round of the graph analysis and the hulls each: d distance, a turn angle, '
				'n crossroads passed; limits with < or <=, joined by and / or'),
			defaultValue=DEFAULT_RADII,
			optional=True
		)
		radii.setMetadata({'widget_wrapper': {'class': RADII_WIDGET}})
		self.addParameter(radii)
		self.addParameter(
			QgsProcessingParameterEnum(
				self.RADIUS_RULE,
				self.tr('Radii formulas counted on: the cheapest route, or along the route the angular search follows'),
				options=RADIUS_RULES,
				allowMultiple=False,
				defaultValue=ALONG_THE_ROUTE
			)
		)
		self.addParameter(
			QgsProcessingParameterBoolean(
				self.TOGGLE_CALCULATE_HULLS,
				self.tr('Calculate service area hulls (one per node and radii formula; their sizes go to the nodes and the street network)'),
				defaultValue=True
			)
		)
		self.addParameter(
			QgsProcessingParameterEnum(
				self.ENUM_HULL_CENTER,
				self.tr('Hull centre: where each service area starts'),
				options=HULL_CENTERS,
				allowMultiple=False,
				defaultValue=GRAPH_NODE
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_ISLANDS,
				self.tr('Removed islands (roads not connected to the main network)')
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_HULLS,
				self.tr('Output hulls layer')
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_INTERSECTION_POINTS,
				self.tr('Output intersection points layer')
			)
		)
		self.addParameter(
			QgsProcessingParameterBoolean(
				self.TOGGLE_CALCULATE_ON_SURFACE_POINTS,
				self.tr('Write the hull origins (where each service area starts)'),
				defaultValue=True
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_ON_SURFACE_POINTS,
				self.tr('Hull origins')
			)
		)
		formula = QgsProcessingParameterExpression(
			self.FORMULA,
			self.tr('Formula (optional), evaluated for every node of the graph: pick a standard one or type an expression'),
			parentLayerParameterName=self.INPUT,
			optional=True
		)
		# drop-down with the standard formulas; given by name, so running without a dialog loads no widgets
		formula.setMetadata({'widget_wrapper': {'class': 'graphvdanalytica.formula_widget.FormulaWidgetWrapper'}})
		self.addParameter(formula)
		self.addParameter(
			QgsProcessingParameterString(
				self.FORMULA_FIELD,
				self.tr('Formula result field'),
				defaultValue='formula'
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_SEGMENTS,
				self.tr('Graph analysis nodes')
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_LINKS,
				self.tr('Graph analysis links'),
				optional=True
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_BUILDINGS,
				self.tr('Graph analysis buildings (graph type buildings only)'),
				optional=True
			)
		)
		self.addParameter(
			QgsProcessingParameterFeatureSink(
				self.OUTPUT_STREETS,
				self.tr('Graph analysis street network (not for graph type buildings)'),
				optional=True
			)
		)

	def radii_text(self, parameters, context):
		"""The radii formulas; an emptied field stays empty (parameterAsString would give the default)."""
		if parameters.get(self.RADII_FORMULA) == '':
			return ''
		return self.parameterAsString(parameters, self.RADII_FORMULA, context)

	def read_options(self, parameters, context):
		"""Read the switches and choices the user made into one object."""
		old = [name for name in REPLACED_PARAMETERS if parameters.get(name) not in (None, '')]
		if old:  # a model or script made for an older version: it would silently get other results
			raise QgsProcessingException('%s no longer exist; write radii and turn costs as %s, e.g. "%s". There is no weight '
				'any more.' % (', '.join(old), self.RADII_FORMULA, DEFAULT_RADII))
		options = SimpleNamespace(
			calculate_hulls=self.parameterAsBool(parameters, self.TOGGLE_CALCULATE_HULLS, context),
			hull_center=self.parameterAsEnum(parameters, self.ENUM_HULL_CENTER, context),
			tolerance=self.parameterAsDouble(parameters, self.NETWORK_TOLERANCE, context),
			entrance_max_distance=self.parameterAsDouble(parameters, self.ENTRANCE_MAX_DISTANCE, context),
			formula=self.formula_text(parameters, context),
			graph_type=self.parameterAsEnum(parameters, self.GRAPH_TYPE, context),
			radius_rule=self.parameterAsEnum(parameters, self.RADIUS_RULE, context),
			formula_field=self.parameterAsString(parameters, self.FORMULA_FIELD, context).strip(),
		)
		options.connect_buildings = options.hull_center == BUILDING_ENTRANCE or options.graph_type == BUILDINGS_GRAPH
		try:
			options.radii = rounds(self.radii_text(parameters, context))
		except ValueError as error:
			raise QgsProcessingException('Radii formula %s' % error)
		options.hull_radii = hull_radii(options.radii) if options.calculate_hulls else []
		options.hull_origins = bool(options.hull_radii) and self.parameterAsBool(parameters,
			self.TOGGLE_CALCULATE_ON_SURFACE_POINTS, context)
		options.size_radii = hull_size_radii(options.graph_type, options.radii, options.calculate_hulls, options.hull_center)
		QgsMessageLog.logMessage('hullCentersChoiceIndex: '+str(options.hull_center), level=Qgis.Info)
		return options

	def formula_text(self, parameters, context):
		"""The Formula as typed (see raw_expression)."""
		return self.raw_expression(parameters, self.FORMULA, context)

	def raw_expression(self, parameters, name, context):
		"""An expression parameter as typed. QGIS turns an expression that does not parse into an
		empty one, so the raw text is used to report the error instead of silently skipping it."""
		raw = parameters.get(name)
		if isinstance(raw, str):
			return raw.strip()
		return self.parameterAsExpression(parameters, name, context).strip()

	def create_sinks(self, parameters, context, source, options):
		"""Create the output layers. Hulls and their origins only when switched on."""
		crs = source.sourceCrs()
		sinks = SimpleNamespace(hulls=None, hull_origins=None, ids={})
		sinks.island_fields = island_fields(source.fields())
		sinks.islands, sinks.ids[self.OUTPUT_ISLANDS] = self.parameterAsSink(parameters, self.OUTPUT_ISLANDS, context,
			sinks.island_fields, source.wkbType(), crs)
		if options.calculate_hulls:
			sinks.hull_fields = hull_fields()
			sinks.hulls, sinks.ids[self.OUTPUT_HULLS] = self.parameterAsSink(parameters, self.OUTPUT_HULLS, context,
				sinks.hull_fields, QgsWkbTypes.Polygon, crs)
		sinks.point_fields = point_fields()
		sinks.intersections, sinks.ids[self.OUTPUT_INTERSECTION_POINTS] = self.parameterAsSink(parameters,
			self.OUTPUT_INTERSECTION_POINTS, context, sinks.point_fields, QgsWkbTypes.Point, crs)
		if options.hull_origins:
			sinks.origin_fields = hull_origin_fields()
			sinks.hull_origins, sinks.ids[self.OUTPUT_ON_SURFACE_POINTS] = self.parameterAsSink(parameters,
				self.OUTPUT_ON_SURFACE_POINTS, context, sinks.origin_fields, QgsWkbTypes.Point, crs)
		sinks.node_fields = analysis_fields(options.graph_type, source.fields(), options.radii,
			options.formula_field if options.formula else None, options.size_radii)
		sinks.nodes, sinks.ids[self.OUTPUT_SEGMENTS] = self.parameterAsSink(parameters, self.OUTPUT_SEGMENTS,
			context, sinks.node_fields, QgsWkbTypes.Point, crs)
		sinks.links = sinks.buildings = sinks.building_fields = None
		sinks.link_fields = link_fields(options.graph_type, sinks.node_fields)
		if self.wanted(parameters, self.OUTPUT_LINKS):
			sinks.links, sinks.ids[self.OUTPUT_LINKS] = self.parameterAsSink(parameters, self.OUTPUT_LINKS,
				context, sinks.link_fields, QgsWkbTypes.LineString, crs)
		buildings_source = self.parameterAsSource(parameters, self.BUILDINGS, context)
		if (options.graph_type == BUILDINGS_GRAPH and buildings_source is not None
				and self.wanted(parameters, self.OUTPUT_BUILDINGS)):
			sinks.building_fields = source_and_node_fields(buildings_source.fields(), sinks.node_fields)
			sinks.buildings, sinks.ids[self.OUTPUT_BUILDINGS] = self.parameterAsSink(parameters,
				self.OUTPUT_BUILDINGS, context, sinks.building_fields, buildings_source.wkbType(), crs)
		sinks.streets = sinks.street_fields = None
		if options.graph_type != BUILDINGS_GRAPH and self.wanted(parameters, self.OUTPUT_STREETS):
			geometry_type = QgsWkbTypes.LineString
			if options.graph_type == ROADS_GRAPH:  # as drawn; their nodes have the attributes of the road already
				sinks.street_fields, geometry_type = sinks.node_fields, source.wkbType()
			elif options.graph_type == INTERSECTIONS_GRAPH:
				sinks.street_fields = half_street_fields(source.fields(), sinks.node_fields)
			else:
				sinks.street_fields = source_and_node_fields(source.fields(), sinks.node_fields)
			sinks.streets, sinks.ids[self.OUTPUT_STREETS] = self.parameterAsSink(parameters,
				self.OUTPUT_STREETS, context, sinks.street_fields, geometry_type, crs)
		return sinks

	@staticmethod
	def wanted(parameters, name):
		"""Whether this optional output was asked for (not skipped in the dialog, given in a script)."""
		return parameters.get(name) not in (None, '')

	def processAlgorithm(self, parameters, context, feedback):
		"""Remove islands, connect buildings, then for each road: service area hull and crossings.
		Then the measures of the chosen graph type and the Formula on every node."""
		setup_debug_log()
		logging.info('begin processAlgorithm')
		timer = StageTimer()
		source = self.parameterAsSource(parameters, self.INPUT, context)
		options = self.read_options(parameters, context)
		formula = None
		if options.formula:  # checked before anything is calculated
			expression_context = self.createExpressionContext(parameters, context, source)
			fields_scope = QgsExpressionContextScope('GraphVDAnalytica output')
			expression_context.appendScope(fields_scope)
			formula = prepare_formula(options.formula, options.formula_field,
				analysis_fields(options.graph_type, source.fields(), options.radii, hulls=options.size_radii), expression_context)
		sinks = self.create_sinks(parameters, context, source, options)
		if formula is not None:
			formula.context.setFields(sinks.node_fields)
		feedback.pushInfo('Rounds: ' + '; '.join('%s: %s' % (r.label, r.text) for r in options.radii))
		roads_graph = options.graph_type == ROADS_GRAPH
		# Hulls at the nodes of the graph are made when the graph is there; of a whole road the node is its middle.
		node_hulls = bool(options.hull_radii) and options.hull_center == GRAPH_NODE and not roads_graph
		progress_share = 100.0 if roads_graph else 10.0 if node_hulls else 50.0  # the other graph types take the rest

		# Islands first: the analysis is only meaningful on one connected network.
		with timer.stage('islands'):
			features, island_roads, island_info = split_off_islands(list(source.getFeatures()), options.tolerance)
			write_islands(sinks.islands, sinks.island_fields, island_roads, island_info)
		feedback.pushInfo('Removed islands (roads not connected to the main network): %d of %d'
			% (len(island_roads), len(island_info)))

		# Buildings: entrance lines from each building to the nearest main network road.
		if options.connect_buildings:
			buildings_source = self.parameterAsSource(parameters, self.BUILDINGS, context)
			if buildings_source is None:
				raise QgsProcessingException(self.tr('Hull centre building entrance and graph type buildings need '
					'a buildings layer.'))
			with timer.stage('buildings'):
				buildings = read_buildings(buildings_source, source.sourceCrs(), context)
				connection = connect_buildings(features, buildings, options.entrance_max_distance)
				connection.buildings = buildings
			features = connection.roads + connection.entrances
			feedback.pushInfo('Buildings with own entrance: %d, sharing an attached building\'s entrance: %d, '
				'too far from a road: %d, touching a road: %d' % (len(connection.entrances),
				len(connection.shared_entrance), len(connection.not_connected), len(connection.touching_road)))
		else:
			connection = no_buildings(features)

		maker = None
		if options.calculate_hulls and not options.hull_radii:
			feedback.pushInfo('No service area hulls: there is no radii formula to limit them; add one such as '
				'd <= 1000')
		if options.hull_radii:
			with timer.stage('hull network'):
				maker = Hulls(TurnCostNetwork(features, options.tolerance), options.hull_radii,
					(sinks.hulls, sinks.hull_fields), (sinks.hull_origins, sinks.origin_fields)
					if options.hull_origins else None)
			if not options.size_radii:
				feedback.pushInfo('The hulls belong to roads and intersections are on several, so the nodes do not get hull '
					'sizes; hull centre graph node gives every one its own')
		with timer.stage('crossings'):
			road_index = RoadIndex(features)

		graph = nx.Graph()
		edges = {}  # road id -> ids of the roads it crosses, in the order found
		turn_angles = {}  # road id -> smallest turn onto each road it crosses (degrees, 0 - 90)
		hulls = {}  # road id -> {run (name of the round): service area hull geometry}
		intersection_number = 1
		non_point_crossings = 0

		for current, feature in enumerate(features):
			log_progress(current, len(features))
			if feedback.isCanceled():
				break
			road_id = feature.id()
			graph.add_node(road_id)

			with timer.stage('crossings'):
				edges[road_id] = []
				turn_angles[road_id] = []
				crossings = []
				for other, crossing in find_crossings(feature, features, road_index):
					crossings.append(crossing)
					if is_single_point(crossing):
						angle = intersection_angle(feature.geometry(), other.geometry(), crossing.asPoint())
						turn_angles[road_id].append(round(min(abs(angle), 180 - abs(angle)), 3))
						write_intersection_point(sinks.intersections, sinks.point_fields,
							intersection_number, road_id, other.id(), crossing, angle)
						intersection_number += 1
					else:
						non_point_crossings += 1
					edges[road_id].append(other.id())
					graph.add_edge(road_id, other.id())

			# With building entrance only entrances get a hull; it starts at the building.
			if options.hull_radii and not node_hulls and (options.hull_center != BUILDING_ENTRANCE
					or road_id in connection.building_of_entrance):
				with timer.stage('hulls'):
					start_points = service_area_start_points(feature.geometry(), options.hull_center, crossings)
					hulls[road_id] = maker.start_at(start_points)
					maker.write(hulls[road_id], start_points, road_id, road_id if options.hull_center == GRAPH_NODE else None)

			# 0 -> 100 over the roads, or -> 50 when the graph analysis moves the bar too.
			feedback.setProgress(int((current + 1) * progress_share / len(features)))

		if roads_graph:
			self.run_road_analysis(graph, features, options, sinks, feedback, timer, connection, formula,
				edges, turn_angles, hulls)
		if not roads_graph and not feedback.isCanceled():
			self.run_segment_analysis(features, options, sinks, feedback, progress_share, connection, formula, timer,
				maker, None if node_hulls else hulls)
		if maker is not None and maker.flat:
			feedback.pushInfo(maker.flat_text())
		for radius in options.radii:
			if radius.report():
				feedback.pushInfo(radius.report())
		if formula is not None:
			feedback.pushInfo('Formula -> field "%s": no number for %d of %d nodes%s' % (formula.field,
				formula.no_number, formula.count, ' (first problem: %s)' % formula.first_error
				if formula.first_error else ''))
		logging.info('crossings that are not a single point (several points or overlaps): %d', non_point_crossings)
		feedback.pushInfo(timer.summary())
		logging.info(timer.summary())
		logging.info('Done with processAlgorithm')
		return sinks.ids

	def run_road_analysis(self, graph, features, options, sinks, feedback, timer, connection, formula,
			edges, turn_angles, hulls):
		"""Graph type roads: measures of every whole road (and entrance) in the graph of roads that cross or
		touch, whole network, written to OUTPUT_SEGMENTS."""
		if options.hull_radii:
			feedback.pushInfo('Graph type roads: measures of the whole network only, the limits are for the hulls')
		with timer.stage('networkx measures'):
			measures = network_measures(graph, is_canceled=feedback.isCanceled)
		if measures is None:
			return
		measures.turn_angles = turn_angles
		feedback.pushInfo(structure_text(measures))
		with timer.stage('writing roads'):
			points = write_output_roads(sinks.nodes, sinks.node_fields, features, edges, measures, hulls,
				connection, feedback, formula, sinks.streets)
			if sinks.links is not None and not feedback.isCanceled():
				write_generated_links(sinks.links, sinks.link_fields, graph.edges(), points)
		feedback.pushInfo('Graph analysis (roads): %d roads, %d links, whole network' % (
			graph.number_of_nodes(), graph.number_of_edges()))

	def hulls_of_nodes(self, maker, starts, count, feedback, progress, timer):
		"""Make and write the hulls that start at the nodes; returns their sizes as columns for the writers.
		starts: [(node number, start point, [(fid, road id) of the nodes it is for])]."""
		hulls = {}
		with timer.stage('hulls'):
			for done, (i, point, nodes) in enumerate(starts, 1):
				if feedback.isCanceled():
					break
				hulls[i] = maker.start_at([point])
				for node_fid, road_id in nodes:
					maker.write(hulls[i], [point], road_id, node_fid)
				progress(done / len(starts))
		return maker.sizes(hulls, count)

	def run_segment_analysis(self, features, options, sinks, feedback, progress_start, connection, formula, timer,
			maker, road_hulls):
		"""The graph of the chosen graph type (not roads) built from the roads (and entrances): the networkx
		measures on its nodes and links (whole network) and its own measures per radius, written to OUTPUT_SEGMENTS.
		maker: Hulls, None without hulls; road_hulls: the hulls of the roads, None when the nodes get their own."""
		hulls_start = progress_start
		if maker is not None and road_hulls is None:
			progress_start += (100 - progress_start) * 0.5  # about the share of the hulls
		hulls_progress = lambda done: feedback.setProgress(  # noqa: E731
			int(hulls_start + done * (progress_start - hulls_start)))
		network_end = progress_start + (100 - progress_start) * 0.1  # about its share of the time
		network_progress = lambda done: feedback.setProgress(  # noqa: E731
			int(progress_start + done * (network_end - progress_start)))
		progress = lambda done: feedback.setProgress(int(network_end + done * (100 - network_end)))  # noqa: E731
		radii_text = ', '.join(radius.label for radius in options.radii)
		if options.graph_type == INTERSECTIONS_GRAPH:
			with timer.stage('graph analysis'):
				graph = IntersectionGraph(features, options.tolerance)
			sizes = {}
			if maker is not None and road_hulls is None:
				starts = [(i, graph.point_geometry(i), [(i + 1, None)]) for i in range(graph.count)]
				sizes = self.hulls_of_nodes(maker, starts, graph.count, feedback, hulls_progress, timer)
			with timer.stage('networkx measures'):
				network = network_measures(graph.links_graph(), feedback.isCanceled, network_progress)
			if network is None:
				return
			feedback.pushInfo(structure_text(network))
			with timer.stage('graph analysis'):
				measures = intersection_measures(graph, options.radii, is_canceled=feedback.isCanceled, progress=progress)
			if measures is None:
				return
			measures = {**networkx_columns(options.graph_type, network, graph.count), **measures,
				**sizes, 'degree': graph.degree}  # streets meeting there, also two to the same intersection
			nodes = write_intersections(sinks.nodes, sinks.node_fields, graph, measures, formula)
			if sinks.streets is not None:
				write_half_streets(sinks.streets, sinks.street_fields, graph, nodes, {f.id(): f for f in features})
			if sinks.links is not None:
				write_street_links(sinks.links, sinks.link_fields, graph)
			feedback.pushInfo('Graph analysis (intersections): %d intersections, %d streets between them, rounds %s, '
				'counted on the cheapest route' % (graph.count, len(graph.links), radii_text))
			return
		with timer.stage('graph analysis'):
			graph = SegmentGraph(features, options.tolerance, pieces=options.graph_type == STREETS_GRAPH)
		buildings = building_nodes(connection.buildings, connection, graph) if options.graph_type == BUILDINGS_GRAPH else []
		sizes = {}
		if maker is not None and road_hulls is None:
			if options.graph_type == BUILDINGS_GRAPH:
				points, of_segment = entrance_points(connection), {}
				for number, _, entrance, i in buildings:  # buildings that share an entrance share its hull
					of_segment.setdefault(i, (i, points[entrance], []))[2].append((number, entrance))
				starts = list(of_segment.values())
			else:
				starts = [(i, node_point(graph.segment_geometry(i)), [(i + 1, graph.road_id[i])]) for i in range(graph.count)]
			sizes = self.hulls_of_nodes(maker, starts, graph.count, feedback, hulls_progress, timer)
		elif maker is not None:
			sizes = maker.sizes({i: road_hulls[road] for i, road in enumerate(graph.road_id) if road in road_hulls}, graph.count)
		along_route = options.radius_rule == ALONG_THE_ROUTE
		with timer.stage('networkx measures'):
			network = network_measures(graph.links_graph(), feedback.isCanceled, network_progress)
		if network is None:
			return
		feedback.pushInfo(structure_text(network))
		with timer.stage('graph analysis'):
			measures = segment_measures(graph, options.radii, is_canceled=feedback.isCanceled,
				progress=progress, along_route=along_route)
		if measures is None:
			return
		measures = {**networkx_columns(options.graph_type, network, graph.count), **measures, **sizes}
		rule = 'along the route' if along_route else 'on the cheapest route'
		if options.graph_type == BUILDINGS_GRAPH:
			nodes = write_building_nodes(sinks.nodes, sinks.node_fields, buildings, connection,
				graph, measures, formula, sinks.buildings, sinks.building_fields)
			if sinks.links is not None:
				write_building_links(sinks.links, sinks.link_fields, graph, connection, nodes)
			feedback.pushInfo('Graph analysis (buildings): %d connected buildings, measured on their entrance segment '
				'in the graph of %d segments, rounds %s, counted %s' % (len(buildings), graph.count, radii_text, rule))
			return
		points = write_segments(sinks.nodes, sinks.node_fields, graph, measures, formula, sinks.streets,
			sinks.street_fields, {f.id(): f for f in features})
		if sinks.links is not None:
			write_generated_links(sinks.links, sinks.link_fields, ((a + 1, b + 1) for a, b in graph.links_graph().edges()),
				points)
		kind = 'streets between junctions' if options.graph_type == STREETS_GRAPH else 'segments'
		feedback.pushInfo('Graph analysis (%s): %d %s, rounds %s, counted %s' % (kind, graph.count, kind,
			radii_text, rule))

	def name(self):
		"""Part of the algorithm id in models and scripts, so it stays as it is."""
		return 'graphvdanalytica'

	def displayName(self):
		return self.tr('GraphVDAnalytica')

	def group(self):
		"""No group: the provider has one algorithm."""
		return ''

	def groupId(self):
		return ''

	def shortHelpString(self):
		"""The help panel on the right of the Processing dialog."""
		return help_html()

	def tr(self, string):
		return QCoreApplication.translate('Processing', string)

	def createInstance(self):
		return GraphVDAnalyticaAlgorithm()
