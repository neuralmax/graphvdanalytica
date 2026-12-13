# coding=utf-8
"""Schematic of the GraphVDAnalytica algorithm as a pyGameCad drawing (particles with text boxes).

What data it accepts, the steps of one run, what it produces and where the results are used, as text
particles joined by arrow links. Output names, graph types and the options of the choice parameters come
from the algorithm itself, so the drawing follows the code.

Writes docs/algorithm_schematic.json (pyGameCad drawing format 1, one particle object on layer 0).
Open or render it with pyGameCad (https://... local repository ~/pyGameCad), from that folder:
    python3 pyGameCad.py -o <plugin>/docs/algorithm_schematic.json
    (z zoom all, o on the object to edit it, x explode into real text boxes and connectors)

Run from the plugins folder:
    QT_QPA_PLATFORM=offscreen python3 -m graphvdanalytica.docs.make_schematic
"""

import json
import math
import os
import textwrap

DOCS_DIR = os.path.dirname(os.path.abspath(__file__))
DRAWING = os.path.join(DOCS_DIR, 'algorithm_schematic.json')
TEXT_HEIGHT = 40
TITLE_HEIGHT = 50
OPTIONS_WIDTH = 42  # characters in a line of options
SCALE_X, SCALE_Y = 1.4, 2.6  # world units per layout unit below
ARROW = {'start': 'none', 'end': 'arrow', 'size': 24}
COLUMNS = {'in': 30, 'step': 560, 'out': 1240, 'below': 560, 'use': 1800}
HUD_ROOM = 0  # empty part on top of the box for pyGameCad's console text; none, it is hidden when rendering (-c)


def outputs_and_graph_types():
	"""{output parameter name: label} and the graph type names, from the algorithm."""
	from graphvdanalytica.graphvdanalytica_algorithm import GRAPH_TYPES, GraphVDAnalyticaAlgorithm
	algorithm = GraphVDAnalyticaAlgorithm()
	algorithm.initAlgorithm({})
	outputs = {p.name(): p.description() for p in algorithm.destinationParameterDefinitions()}
	return outputs, [option.split(':')[0] for option in GRAPH_TYPES]


def option_lines(label, options):
	"""'label: option / option ...' broken into lines; the remarks in brackets are left out."""
	names = ' / '.join(option.split(' (')[0] for option in options)
	return '\n'.join(textwrap.wrap(label + ': ' + names, OPTIONS_WIDTH))


def boxes(outputs, graph_types):
	"""[(key, column, y, text, height)] of every box, and [(from key, to key, curve)] of every link."""
	from graphvdanalytica.graphvdanalytica_algorithm import RADIUS_RULES
	from graphvdanalytica.vda_core import HULL_CENTERS
	out = lambda name, *lines: '\n'.join([outputs[name]] + list(lines))  # noqa: E731
	items = [
		('title', 'step', 20, 'GraphVDAnalytica\nQGIS Processing Toolbox, one run of the algorithm', TITLE_HEIGHT),
		# data it accepts
		('roads', 'in', 140, 'Input street network\nroad centrelines (lines)', TEXT_HEIGHT),
		('buildings', 'in', 260, 'Buildings (optional)\npolygons, for graph type buildings\nor hull centre building entrance',
			TEXT_HEIGHT),
		('parameters', 'in', 440, 'Parameters\nnetwork tolerance, graph type,\nmaximum entrance length,\n'
			'radii formulas (analysis and hulls):\nd distance, a turn angle,\nn crossroads passed,\nlimits joined by and / or,\n'
			'radius rule, hull centre, formula', TEXT_HEIGHT),
		# one run
		('islands', 'step', 120, '1 Remove islands\nroads not joined to the main network', TEXT_HEIGHT),
		('connect', 'step', 200, '2 Connect buildings\nentrance line to the nearest road', TEXT_HEIGHT),
		('crossings', 'step', 280, '3 Crossings\nwhere roads cross or touch', TEXT_HEIGHT),
		('hulls', 'step', 380, '4 Service area hulls\none per node (or road) and formula,\nsizes go to the nodes\n' + option_lines('hull centre', HULL_CENTERS),
			TEXT_HEIGHT),
		('graph', 'step', 490, '5 Graph analysis\n' + option_lines('graph type', graph_types) + '\n'
			+ 'whole network, then one round\nper radii formula,\n' + option_lines('counted on', RADIUS_RULES), TEXT_HEIGHT),
		('formula', 'step', 590, '6 Formula\nss_ functions on every node', TEXT_HEIGHT),
		# what it produces
		('o islands', 'out', 110, out('OUTPUT_ISLANDS', 'component_id, component_size'), TEXT_HEIGHT),
		('o crossings', 'out', 255, out('OUTPUT_INTERSECTION_POINTS', 'fida, fidb, angle'), TEXT_HEIGHT),
		('o hulls', 'out', 340, out('OUTPUT_HULLS', 'node_fid, road_fid, run, formula,\narea, perimeter'), TEXT_HEIGHT),
		('o starts', 'out', 415, out('OUTPUT_ON_SURFACE_POINTS', 'node_fid, road_fid;\nwhere each service area starts'), TEXT_HEIGHT),
		('o graph', 'out', 535, out('OUTPUT_SEGMENTS', 'points, one per node of the graph type',
			'all (networkx): degree, closeness, eigenvector,', 'td_rn, nc_rn, entropy_rn, ch_rn, weak_point,', 'neighbourhood, square_clustering',
			'segments, streets, buildings: nc, atd, mtd,', 'ttd, ach, nach, nain per formula rn, r400 ...',
			'intersections: nc, ttd, mtd, ch per formula', 'all: hull area, perimeter per formula',
			'(formula)'), TEXT_HEIGHT),
		('o links', 'out', 635, out('OUTPUT_LINKS', 'lines: the streets, or made between two nodes;\nbuildings: with the measures of the nearest building'), TEXT_HEIGHT),
		('o buildings', 'out', 695, out('OUTPUT_BUILDINGS', 'polygons, their attributes and the measures'), TEXT_HEIGHT),
		('o streets', 'below', 760, out('OUTPUT_STREETS', 'lines, the attributes of their road and the measures;\nintersections: each street cut in two, a half per intersection'), TEXT_HEIGHT),
		# where the results go
		('use', 'use', 370, 'Used in QGIS\nthematic maps, field calculator\nwith ss_ functions (integration,\n'
			'NACH, NAIN, entropy), models', TEXT_HEIGHT),
	]
	links = [
		('roads', 'islands', 'z'), ('buildings', 'connect', 'z'),
		('parameters', 'hulls', 'z'), ('parameters', 'graph', 'z'), ('parameters', 'formula', 'z'),
		('islands', 'connect', False), ('connect', 'crossings', False), ('crossings', 'hulls', False),
		('hulls', 'graph', False), ('graph', 'formula', False),
		('islands', 'o islands', 'z'), ('crossings', 'o crossings', 'z'),
		('hulls', 'o hulls', 'z'), ('hulls', 'o starts', 'z'), ('graph', 'o graph', 'z'), ('formula', 'o graph', 'z'),
		('formula', 'o links', 'z'), ('formula', 'o buildings', 'z'), ('formula', 'o streets', False),
		('o graph', 'use', 'z'),
	]
	return items, links


def drawing(items, links):
	"""pyGameCad drawing: one particle object, a text particle per box, an arrow spring per link."""
	index = {key: i for i, (key, *_) in enumerate(items)}
	particles = []
	for key, column, y, text, height in items:
		frame = 'superellipse' if key in ('title', 'use') else 'rectangle' if column in ('in', 'out', 'below') else 'roundrect'
		label = {'text': text, 'frame': frame, 'height': height, 'baseSize': 10}
		particles.append([COLUMNS[column] * SCALE_X, y * SCALE_Y, 10, 100, 0, 0, '', [0, 0, 255], 0.9, label])
	springs = []
	for a, b, curve in links:
		pa, pb = particles[index[a]], particles[index[b]]
		length = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
		springs.append([index[a], index[b], length, 0.5, curve, dict(ARROW)])
	xs, ys = [p[0] for p in particles], [p[1] for p in particles]
	margin_x, margin_y = 470, 120  # half the widest box, about one box
	height = max(ys) - min(ys) + 2 * margin_y
	top = height * HUD_ROOM
	box = [min(xs) - margin_x, min(ys) - margin_y - top, max(xs) - min(xs) + 2 * margin_x, height + top]
	settings = {'gravity': 0.0, 'size': 10, 'mass': 100, 'strength': 0.5, 'collisions': False, 'attraction': False,
		'airDrag': True}
	layer = {'color': [255, 255, 255], 'M4': 1000, 'power': 80, 'feedRate': 1000}
	empty = {kind: [] for kind in ('line', 'circle', 'bezier', 'arc', 'rectangle', 'roundrect', 'superellipse', 'path')}
	return {'format': 'pyGameCad', 'version': 1, 'layers': {'0': layer},
		'data': {'0': dict(empty, particles=[{'box': box, 'particles': particles, 'springs': springs,
			'settings': settings}])}}


def main():
	outputs, graph_types = outputs_and_graph_types()
	with open(DRAWING, 'w') as f:
		json.dump(drawing(*boxes(outputs, graph_types)), f, indent=1)
	print('written', DRAWING)


if __name__ == '__main__':
	import sys
	sys.path.append('/usr/share/qgis/python/plugins')  # QGIS Processing, imported by the algorithm
	from qgis.core import QgsApplication
	app = QgsApplication([], False)
	app.initQgis()
	main()
	sys.stdout.flush()
	os._exit(0)
