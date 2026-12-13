# -*- coding: utf-8 -*-
"""GraphVDAnalytica functions for QGIS expressions (field calculator, Formula parameter, labels ...).

They show up in the 'GraphVDAnalytica' group of every expression builder while the plugin is loaded.

Formula functions turn measures the plugin calculates (total depth, node count, choice ...)
into the space syntax indicators from the theory slides (theory/Topic 2-4.pptx).
Value functions return a measure of the current road from the plugin's output fields.

NULL in gives NULL out. An undefined result (e.g. division by zero) also gives NULL.
"""

import json
import math
import re

from qgis.core import QgsExpression, QgsFeatureRequest, register_function

GROUP = 'GraphVDAnalytica'

_MEAN_DEPTH = 'ss_mean_depth(ss_total_depth(), ss_node_count())'
# Formulas offered in the Formula drop-down of the algorithm: (name, result field, expression), for one node of
# the graph analysis, whole network. Depth is the fewest steps. standard_formulas() picks the ones that fit.
STANDARD_FORMULAS = [
	('Mean depth', 'mean_depth', _MEAN_DEPTH),
	('Relative asymmetry (RA)', 'ra', 'ss_ra(%s, ss_node_count())' % _MEAN_DEPTH),
	('Real relative asymmetry (RRA)', 'rra', 'ss_rra(%s, ss_node_count())' % _MEAN_DEPTH),
	('Integration', 'integration', 'ss_integration(%s, ss_node_count())' % _MEAN_DEPTH),
	('Normalised choice', 'choice_norm', 'ss_choice_normalised(ss_choice(), ss_node_count())'),
]
# The same for graph types measured by turns (NACH and NAIN are fields already).
ANGULAR_FORMULAS = [
	('Angular mean depth', 'ang_mean_depth', 'ss_angular_mean_depth("atd_rn", "nc_rn")'),
	('Angular integration', 'ang_integration', 'ss_angular_integration("atd_rn", "nc_rn")'),
	('Normalised angular choice', 'ang_choice_norm', 'ss_angular_choice_normalised("ach_rn", "nc_rn")'),
]


def _ratio(numerator, denominator):
	return None if denominator == 0 else numerator / denominator


# --- Formula functions ----------------------------------------------------------------

def ss_mean_depth(td, k, feature, parent):
	"""Mean depth: how deep, on average, the other nodes are from this one.
	<p><code>MD = TD / (k - 1)</code></p>
	<p>td: total depth, k: node count (the node itself included)</p>
	<p>Example: <code>ss_mean_depth(17, 10)</code> &rarr; 1.889 (Topic 2, slide 25)</p>"""
	return _ratio(td, k - 1)


def ss_ra(md, k, feature, parent):
	"""Relative asymmetry: mean depth scaled between the shallowest (0) and the deepest (1) graph of k nodes.
	<p><code>RA = 2 (MD - 1) / (k - 2)</code></p>
	<p>md: mean depth, k: node count</p>
	<p>Example: <code>ss_ra(ss_mean_depth(17, 10), 10)</code> &rarr; 0.222 (Topic 2, slide 25)</p>"""
	return _ratio(2 * (md - 1), k - 2)


def ss_d_value(k, feature, parent):
	"""Diamond value: RA of the 'diamond' graph with k nodes, used to compare graphs of different size.
	<p><code>D = 2 (k (log2((k + 2) / 3) - 1) + 1) / ((k - 1) (k - 2))</code></p>
	<p>k: node count</p>
	<p>Example: <code>ss_d_value(10)</code> &rarr; 0.306 (Topic 2, slide 27)</p>"""
	if k <= 2:
		return None
	return 2 * (k * (math.log2((k + 2) / 3) - 1) + 1) / ((k - 1) * (k - 2))


def _rra(md, k):
	ra = _ratio(2 * (md - 1), k - 2)
	d = ss_d_value(k, None, None)
	return None if ra is None or not d else ra / d


def ss_rra(md, k, feature, parent):
	"""Real relative asymmetry: RA divided by the diamond value of a graph with the same node count.
	<p><code>RRA = RA / D</code></p>
	<p>md: mean depth, k: node count</p>
	<p>Example: <code>ss_rra(ss_mean_depth(17, 10), 10)</code> &rarr; 0.727 (Topic 2, slide 28: 0.725)</p>"""
	return _rra(md, k)


def ss_integration(md, k, feature, parent):
	"""Integration (axial): the inverse of real relative asymmetry; higher is more integrated.
	<p><code>I = 1 / RRA</code></p>
	<p>md: mean depth, k: node count</p>
	<p>Example: <code>ss_integration(ss_mean_depth(17, 10), 10)</code> &rarr; 1.375 (Topic 2, slide 29: 1.379)</p>"""
	rra = _rra(md, k)
	return None if not rra else 1 / rra


def ss_choice_normalised(ch, n, feature, parent):
	"""Normalised choice (axial): choice divided by the number of pairs of other nodes.
	<p><code>Cb = Ch / ((n - 1) (n - 2) / 2)</code></p>
	<p>ch: choice (shortest paths between other nodes passing this one), n: node count</p>
	<p>Example: <code>ss_choice_normalised(3, 4)</code> &rarr; 1 (Topic 2, slide 37)</p>"""
	return _ratio(ch, (n - 1) * (n - 2) / 2)


def ss_angular_choice_normalised(ch, n, feature, parent):
	"""Normalised angular choice: choice divided by the number of ordered pairs of other nodes
	(angular shortest paths from y to z and from z to y can differ).
	<p><code>Cb = ACH / ((n - 1) (n - 2))</code></p>
	<p>ch: angular choice, n: node count</p>
	<p>Example: <code>ss_angular_choice_normalised(3, 4)</code> &rarr; 0.5 (Topic 3, slide 11)</p>"""
	return _ratio(ch, (n - 1) * (n - 2))


def ss_angular_mean_depth(atd, n, feature, parent):
	"""Angular mean depth.
	<p><code>AMD = ATD / n</code></p>
	<p>atd: angular total depth (90 degrees = 1), n: node count</p>
	<p>Example: <code>ss_angular_mean_depth(50, 10)</code> &rarr; 5 (Topic 3, slide 16)</p>"""
	return _ratio(atd, n)


def ss_angular_integration(atd, n, feature, parent):
	"""Angular integration: node count over angular mean depth.
	<p><code>AI = n / AMD = n&sup2; / ATD</code></p>
	<p>atd: angular total depth, n: node count</p>
	<p>Example: <code>ss_angular_integration(50, 10)</code> &rarr; 2 (Topic 3, slide 17)</p>"""
	return _ratio(n * n, atd)


def ss_nach(ach, atd, feature, parent):
	"""Normalised angular choice (Hillier). Real cities range ~0.7 to ~1.5;
	1.2 shops appear, 1.3 continuous ground-floor commerce, 1.4 district centre, 1.5 city centre.
	<p><code>NACH = log(ACH + 1) / log(ATD + 3)</code></p>
	<p>ach: angular choice, atd: angular total depth (both within the same radius)</p>
	<p>Example: <code>ss_nach(99, 97)</code> &rarr; 1 (Topic 4, slide 4)</p>"""
	return _ratio(math.log(ach + 1), math.log(atd + 3))


def ss_nain(atd, n, feature, parent):
	"""Normalised angular integration (ATD grows with n^1.2 in real cities).
	<p><code>NAIN = n^1.2 / ATD</code></p>
	<p>atd: angular total depth, n: node count (both within the same radius)</p>
	<p>Example: <code>ss_nain(50, 10)</code> &rarr; 0.317 (Topic 4, slide 14)</p>"""
	return _ratio(n ** 1.2, atd)


# --- Value functions: a measure of the current road or other node -----------------------------------------

def _field_value(feature, *names):
	"""Value of the first of these fields the feature has."""
	for name in names:
		if feature is not None and feature.fields().indexOf(name) >= 0:
			return feature[name]
	return None


def _hull_value(feature, name, runs):
	"""Hull size of a round: runs is [its name] (r400); when empty the first one, name_r400 ..., or the field without a
	radius of older outputs."""
	if feature is None:
		return None
	if len(runs) > 1:
		raise ValueError('only one name of a round, such as r1000, can be given')
	if runs:
		return _field_value(feature, *[field for field in feature.fields().names()
			if field.lower() == ('%s_%s' % (name, runs[0])).lower()])
	return _field_value(feature, *[field for field in feature.fields().names() if _is_hull_field(field, name)])


def _is_hull_field(field, name):
	return field.lower() == name.lower() or field.lower().startswith(name.lower() + '_r')


def ss_degree(feature, parent):
	"""Degree of the current road: the number of other roads it touches or crosses.
	<p>Reads the <code>degree</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>ss_degree() * 2</code></p>"""
	return _field_value(feature, 'degree')


def ss_closeness(feature, parent):
	"""Closeness of the current road: (node count - 1) / total depth (networkx closeness centrality).
	<p>Reads the <code>closeness</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>1 / ss_closeness()</code> is the mean depth</p>"""
	return _field_value(feature, 'closeness')


def ss_eigenvector(feature, parent):
	"""Eigenvector centrality of the current road: central when the roads it crosses are central
	(largest eigenvector of the road graph, length 1; 0 when no road crosses another).
	<p>Reads the <code>eigenvector</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>ss_eigenvector() / maximum(ss_eigenvector())</code> (1 for the most central road)</p>"""
	return _field_value(feature, 'eigenvector')


def ss_total_depth(feature, parent):
	"""Total depth of the current node (road, segment, street ...): the sum of the fewest steps to every other
	node (whole network).
	<p>Reads the <code>td_rn</code> (graph type roads) or <code>ttd_rn</code> field of the GraphVDAnalytica output;
	NULL elsewhere.</p>
	<p>Example: <code>ss_mean_depth(ss_total_depth(), ss_node_count())</code></p>"""
	return _field_value(feature, 'td_rn', 'ttd_rn')


def ss_node_count(feature, parent):
	"""Node count of the current node (road, segment, street ...): the nodes reachable from it, itself included
	(whole network).
	<p>Reads the <code>nc_rn</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>ss_integration(ss_mean_depth(ss_total_depth(), ss_node_count()), ss_node_count())</code></p>"""
	return _field_value(feature, 'nc_rn')


def ss_entropy(feature, parent):
	"""Entropy of the current road's depth distribution (whole network), as depthmapX axial Entropy:
	-sum p_d log2 p_d, p_d = roads at depth d / node count. Low when most roads are at few depths.
	<p>Reads the <code>entropy_rn</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>ss_entropy() / log(2, ss_node_count())</code></p>"""
	return _field_value(feature, 'entropy_rn')


def ss_relativised_entropy(feature, parent):
	"""Relativised entropy of the current road (whole network), as depthmapX axial Relativised Entropy:
	sum p_d log2(p_d / q_d), q_d = D^(d-1) e^-D / d!, D = mean depth: how far the depth distribution is
	from the one expected for that mean depth.
	<p>Reads the <code>rel_entropy_rn</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>ss_relativised_entropy() - ss_entropy()</code></p>"""
	return _field_value(feature, 'rel_entropy_rn')


def ss_choice(feature, parent):
	"""Choice of the current node (road, segment, street ...): shortest paths between pairs of other ones that pass it (whole
	network).
	<p>Reads the <code>ch_rn</code> field of the GraphVDAnalytica output (on intersections by metric
	shortest paths, <code>ch_steps_rn</code> without the radius n); NULL elsewhere.</p>
	<p>Example: <code>ss_choice_normalised(ss_choice(), ss_node_count())</code></p>"""
	return _field_value(feature, 'ch_rn', 'ch_steps_rn')


def ss_weak_point(feature, parent):
	"""Weak point: how many nodes are cut off from the rest of the network when the current one is closed; 0 when all
	stay connected.
	<p>Reads the <code>weak_point</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>ss_weak_point() / ss_node_count()</code> (share of the network that is cut off)</p>"""
	return _field_value(feature, 'weak_point')


def ss_neighbourhood(feature, parent):
	"""Neighbourhood: number of the group of the current node, nodes linked more to each other than to the rest
	(Louvain method); 1 is the largest. A name, not a quantity.
	<p>Reads the <code>neighbourhood</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>if(ss_neighbourhood() = 1, ss_choice(), 0)</code></p>"""
	return _field_value(feature, 'neighbourhood')


def ss_square_clustering(feature, parent):
	"""Square clustering: share of the possible squares at the current node that are there; 0 in trees with dead ends,
	higher in grids. Made for graph type intersections.
	<p>Reads the <code>square_clustering</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Example: <code>ss_square_clustering() * ss_degree()</code></p>"""
	return _field_value(feature, 'square_clustering')


def ss_hull_area(values, feature, parent):
	"""Area of the current node's service area convex hull.
	<p><code>ss_hull_area()</code>: for the first radii formula; <code>ss_hull_area('r10')</code>: for the one of that
	name. The dialog shows the names below the radii formulas.</p>
	<p>Reads the <code>convexHullArea_r...</code> fields of the GraphVDAnalytica output; NULL elsewhere. The same as the
	field, e.g. <code>"convexHullArea_r10"</code>.</p>
	<p>Examples: <code>ss_hull_area() / 10000</code> (hectares), <code>ss_hull_area('r1000') / ss_hull_area('r10')</code></p>"""
	return _hull_value(feature, 'convexHullArea', values)


def ss_hull_perimeter(values, feature, parent):
	"""Perimeter of the current node's service area convex hull.
	<p><code>ss_hull_perimeter()</code>: for the first radii formula; <code>ss_hull_perimeter('r10')</code>: for the one
	of that name. The dialog shows the names below the radii formulas.</p>
	<p>Reads the <code>convexHullPerimeter_r...</code> fields of the GraphVDAnalytica output; NULL elsewhere. The same as
	the field, e.g. <code>"convexHullPerimeter_r10"</code>.</p>
	<p>Example: <code>ss_hull_area() / ss_hull_perimeter()</code></p>"""
	return _hull_value(feature, 'convexHullPerimeter', values)


def ss_turn_angles(feature, parent):
	"""Turn angles of the current road: for every road it crosses, the smallest change of direction
	needed to turn onto it, 0 to 90 degrees (90 = at a right angle), as an array.
	<p>Reads the <code>turn_angles</code> field of the GraphVDAnalytica output; NULL elsewhere.</p>
	<p>Examples: <code>array_max(ss_turn_angles())</code>, <code>array_mean(ss_turn_angles())</code>,
	<code>array_length(array_filter(ss_turn_angles(), @element &lt; 30))</code></p>"""
	text = _field_value(feature, 'turn_angles')
	if text is None or str(text) == 'NULL':
		return None
	return [float(angle) for angle in json.loads(text)]


FORMULA_FUNCTIONS = [ss_mean_depth, ss_ra, ss_d_value, ss_rra, ss_integration, ss_choice_normalised,
	ss_angular_choice_normalised, ss_angular_mean_depth, ss_angular_integration, ss_nach, ss_nain]
# function: the field it reads, or the fields, the first one present counts
VALUE_FUNCTIONS = {ss_degree: 'degree', ss_closeness: 'closeness', ss_eigenvector: 'eigenvector', ss_total_depth: ('td_rn', 'ttd_rn'),
	ss_node_count: 'nc_rn', ss_entropy: 'entropy_rn', ss_relativised_entropy: 'rel_entropy_rn', ss_choice: ('ch_rn', 'ch_steps_rn'),
	ss_weak_point: 'weak_point', ss_neighbourhood: 'neighbourhood', ss_square_clustering: 'square_clustering',
	ss_hull_area: 'convexHullArea', ss_hull_perimeter: 'convexHullPerimeter',
	ss_turn_angles: 'turn_angles'}
HULL_FUNCTIONS = [ss_hull_area, ss_hull_perimeter]  # their fields have a radius at the end
FUNCTION_NAMES = [f.__name__ for f in FORMULA_FUNCTIONS] + [f.__name__ for f in VALUE_FUNCTIONS]


def _fields_read(function):
	fields = VALUE_FUNCTIONS[function]
	return (fields,) if isinstance(fields, str) else fields


def missing_fields(expression, names):
	"""Fields the expression (text) needs that are not in names, sorted; by itself or through a value function."""
	parsed = QgsExpression(expression)
	have = {name.lower() for name in names}
	called = parsed.referencedFunctions()
	missing, read_by_functions = set(), set()
	for function in VALUE_FUNCTIONS:
		if function.__name__ in called:
			fields = _fields_read(function)
			read_by_functions.update(fields)
			if function in HULL_FUNCTIONS:
				found = any(_is_hull_field(name, fields[0]) for name in names)
				for run in re.findall(r"\b%s\s*\(\s*'([^']*)'" % function.__name__, expression, re.IGNORECASE):
					field = '%s_%s' % (fields[0], run)
					if field.lower() not in have:
						missing.add(field)
			else:
				found = have & {field.lower() for field in fields}
			if not found:
				missing.add(fields[0])
	for column in parsed.referencedColumns() - read_by_functions:
		if column and column != QgsFeatureRequest.ALL_ATTRIBUTES and column.lower() not in have:
			missing.add(column)
	return sorted(missing)


def standard_formulas(names):
	"""The standard formulas that can be worked out from the fields in names."""
	return [formula for formula in STANDARD_FORMULAS + ANGULAR_FORMULAS if not missing_fields(formula[2], names)]


_registered = []  # keep the QGIS function objects alive while they are registered


def register_functions():
	"""Add the GraphVDAnalytica functions to QGIS expressions (called when the provider loads)."""
	unregister_functions()
	for function in FORMULA_FUNCTIONS:
		_registered.append(register_function(function, 'auto', GROUP, register=False, referenced_columns=[]))
	for function in VALUE_FUNCTIONS:
		columns = [QgsFeatureRequest.ALL_ATTRIBUTES] if function in HULL_FUNCTIONS else list(_fields_read(function))
		arguments = -1 if function in HULL_FUNCTIONS else 'auto'  # -1: any number, the name of the round may be left out
		_registered.append(register_function(function, arguments, GROUP, register=False, referenced_columns=columns))
	for qgs_function in _registered:
		if QgsExpression.isFunctionName(qgs_function.name()):
			QgsExpression.unregisterFunction(qgs_function.name())
		QgsExpression.registerFunction(qgs_function)


def unregister_functions():
	"""Remove the GraphVDAnalytica functions again (called when the provider unloads)."""
	for name in FUNCTION_NAMES:
		if QgsExpression.isFunctionName(name):
			QgsExpression.unregisterFunction(name)
	_registered.clear()
