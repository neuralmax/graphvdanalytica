# coding=utf-8
"""The worked example of docs/documentation.md: a made-up town of two districts, one run of the plugin on it, and the picture.

Writes, next to this file:
- example_streets.gpkg: the input street network (layer streets, field name), to repeat the run in QGIS
- example_results.png: six maps of the results
and prints the numbers the documentation quotes.

Run from the plugins folder (needs matplotlib, which the plugin itself does not):
    QT_QPA_PLATFORM=offscreen python3 -m graphvdanalytica.docs.make_example
"""

import os
import sys

DOCS_DIR = os.path.dirname(os.path.abspath(__file__))
STREETS = os.path.join(DOCS_DIR, 'example_streets.gpkg')
PICTURE = os.path.join(DOCS_DIR, 'example_results.png')
EAST, NORTH = 500000, 6090000  # where the town is in EPSG:3346; the drawing below is from its south-west corner

# Metres. Streets have a vertex wherever another one joins, as the plugin needs.
XS, YS = (0, 110, 200, 310, 400), (0, 90, 200, 290)
ROADS = [('Bridge Street', [(x, 200) for x in XS] + [(520, 200), (600, 190)])]
ROADS += [(name, [(x, y) for x in XS]) for name, y in (('South Street', 0), ('Mill Street', 90), ('North Street', 290))]
ROADS += [(name, [(x, y) for y in YS]) for name, x in zip(
	('West Lane', 'Church Lane', 'Market Lane', 'School Lane', 'River Lane'), XS)]
ROADS += [
	('Orchard Road', [(600, 190), (690, 160), (790, 150), (880, 100)]),
	('Apple Close', [(690, 160), (680, 60), (720, 0)]),
	('Pear Close', [(790, 150), (800, 250), (770, 310)]),
	('Plum Close', [(880, 100), (960, 140)]),
	('Cherry Close', [(880, 100), (870, 10)]),
	('Hill Road', [(600, 190), (630, 280), (700, 330)]),
	('Island Path', [(560, 20), (610, 60), (600, 110)]),  # joins nothing: an island
]
PARAMETERS = {
	'GRAPH_TYPE': 1,  # streets between junctions
	'RADII_FORMULA': 'd <= 300',
	'ENUM_HULL_CENTER': 5,  # graph node
	'FORMULA': 'ss_integration(ss_mean_depth(ss_total_depth(), ss_node_count()), ss_node_count())',
	'FORMULA_FIELD': 'integration',
}
OUTPUTS = ('OUTPUT_SEGMENTS', 'OUTPUT_STREETS', 'OUTPUT_LINKS', 'OUTPUT_HULLS', 'OUTPUT_ON_SURFACE_POINTS',
	'OUTPUT_ISLANDS', 'OUTPUT_INTERSECTION_POINTS')
HULLS_OF = ('Market Lane', 'Cherry Close')  # the hulls on the last map start in the middle of these

INK, SECOND_INK, GROUND, QUIET = '#191919', '#666666', '#ffffff', '#c9c9c9'
BLUES = ['#b6d5f8', '#84b9f3', '#519ced', '#257de0', '#1b64be', '#0e3d7e']  # light to dark: low to high
GROUPS = ['#f2a600', '#00b894', '#6a4ce2', '#f47230', '#257de0']  # groups that touch differ for colour blind readers too
HULLS = ['#257de0', '#f47230']


def write_streets():
	"""Write example_streets.gpkg; returns the same streets as a layer in memory, so the file is not open afterwards."""
	from qgis.core import (QgsCoordinateTransformContext, QgsFeature, QgsGeometry, QgsPointXY, QgsVectorFileWriter,
		QgsVectorLayer)
	layer = QgsVectorLayer('LineString?crs=EPSG:3346&field=name:string', 'streets', 'memory')
	features = []
	for name, points in ROADS:
		feature = QgsFeature(layer.fields())
		feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(EAST + x, NORTH + y) for x, y in points]))
		feature['name'] = name
		features.append(feature)
	layer.dataProvider().addFeatures(features)
	options = QgsVectorFileWriter.SaveVectorOptions()
	options.layerName = 'streets'
	error = QgsVectorFileWriter.writeAsVectorFormatV3(layer, STREETS, QgsCoordinateTransformContext(), options)
	if error[0] != QgsVectorFileWriter.NoError:
		raise RuntimeError(error[1])
	return layer


def run(layer):
	"""One run of the plugin: {output name: layer}."""
	import processing
	from qgis.core import QgsProcessingContext, QgsProcessingFeedback, QgsProject
	QgsProject.instance().addMapLayer(layer)
	context = QgsProcessingContext()
	context.setProject(QgsProject.instance())
	feedback = QgsProcessingFeedback()
	found = processing.run('graphvdanalytica:graphvdanalytica', {'INPUT': layer, **PARAMETERS,
		**{name: 'TEMPORARY_OUTPUT' for name in OUTPUTS}}, context=context, feedback=feedback)
	print(feedback.textLog())
	return found


def line(feature):
	"""x and y of a line, from the corner of the town."""
	points = feature.geometry().asPolyline() or feature.geometry().asMultiPolyline()[0]
	return [p.x() - EAST for p in points], [p.y() - NORTH for p in points]


def draw(outputs):
	import matplotlib
	matplotlib.use('Agg')
	import matplotlib.pyplot as plt
	from matplotlib.colors import LinearSegmentedColormap, Normalize
	plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'text.color': INK})
	streets = list(outputs['OUTPUT_STREETS'].getFeatures())
	lines = [line(street) for street in streets]
	figure, axes = plt.subplots(3, 2, figsize=(13, 10.6), facecolor=GROUND)
	blues = LinearSegmentedColormap.from_list('blues', BLUES)

	def panel(ax, title, text):
		ax.set_title(title, loc='left', fontsize=13, fontweight='bold', pad=22)
		ax.text(0, 1.03, text, transform=ax.transAxes, color=SECOND_INK, fontsize=10)
		ax.set_aspect('equal')
		ax.set_xlim(-30, 990)
		ax.set_ylim(-80, 340)
		ax.axis('off')

	def plain(ax, width=2, colour=QUIET):
		for x, y in lines:
			ax.plot(x, y, color=colour, lw=width, solid_capstyle='round', zorder=1)

	def measure(ax, field, form, none=None):
		"""Streets coloured by a field, from its lowest to its highest value; none: value drawn as nothing to see."""
		values = [street[field] for street in streets]
		shown = [v for v in values if v != none]
		scale = Normalize(min(shown), max(shown))
		plain(ax)
		for (x, y), value in sorted(zip(lines, values), key=lambda pair: pair[1]):
			if value != none:
				ax.plot(x, y, color=blues(scale(value)), lw=5, solid_capstyle='round', zorder=2)
		bar = figure.colorbar(plt.cm.ScalarMappable(scale, blues), cax=ax.inset_axes([0.36, 0.02, 0.26, 0.03]),
			orientation='horizontal', ticks=[min(shown), max(shown)], format=form)
		bar.outline.set_visible(False)
		bar.ax.tick_params(length=0, labelsize=9, labelcolor=SECOND_INK)

	ax = axes[0][0]
	panel(ax, '1  The streets', 'Old town, bridge and estate. Dashed: an island, removed by the plugin')
	plain(ax, 3, '#666666')
	for island in outputs['OUTPUT_ISLANDS'].getFeatures():
		ax.plot(*line(island), color='#666666', lw=2, ls=(0, (2, 2)))
	for text, x, y in (('Old town', 200, -38), ('Bridge', 460, 215), ('Estate', 800, -38)):
		ax.text(x, y, text, ha='center', color=INK, fontsize=11)
	ax.plot([0, 100], [-65, -65], color=INK, lw=2, solid_capstyle='butt')
	ax.text(108, -65, '100 m', va='center', color=SECOND_INK, fontsize=9)

	ax = axes[0][1]
	panel(ax, '2  Integration', 'Field integration: how few steps it is to all the other streets')
	measure(ax, 'integration', '%.2f')

	ax = axes[1][0]
	panel(ax, '3  Through-movement', 'Field nach_rn: how many routes between other streets pass; grey: none')
	measure(ax, 'nach_rn', '%.2f', 0)

	ax = axes[1][1]
	panel(ax, '4  Weak points', 'Field weak_point: streets cut off when this one is closed; grey: none')
	measure(ax, 'weak_point', '%d', 0)
	for street, (x, y) in zip(streets, lines):
		if street['weak_point']:
			point = street.geometry().interpolate(street.geometry().length() / 2).asPoint()
			ax.annotate(str(street['weak_point']), (point.x() - EAST, point.y() - NORTH), (0, 9),
				textcoords='offset points', ha='center', fontsize=10)

	ax = axes[2][0]
	panel(ax, '5  Neighbourhoods', 'Field neighbourhood: streets linked more to each other than to the rest')
	for street, (x, y) in zip(streets, lines):
		number = street['neighbourhood']
		ax.plot(x, y, color=GROUPS[number - 1], lw=5, solid_capstyle='round', zorder=2)
		point = street.geometry().interpolate(street.geometry().length() / 2).asPoint()
		ax.text(point.x() - EAST, point.y() - NORTH, str(number), ha='center', va='center', fontsize=9,
			bbox={'boxstyle': 'circle,pad=0.2', 'fc': GROUND, 'ec': 'none'}, zorder=5)

	ax = axes[2][1]
	panel(ax, '6  Within 300 m', 'Hulls r300 of two streets: what can be reached from the dot')
	plain(ax, 2, '#9a9a9a')
	nodes = {f['fid']: f for f in outputs['OUTPUT_SEGMENTS'].getFeatures()}
	for number, node in enumerate(example_nodes(outputs)):
		hull = next(h for h in outputs['OUTPUT_HULLS'].getFeatures() if h['node_fid'] == node['fid'])
		ring = hull.geometry().asPolygon()[0]
		x, y = [p.x() - EAST for p in ring], [p.y() - NORTH for p in ring]
		ax.fill(x, y, color=HULLS[number], alpha=0.18, lw=0)
		ax.plot(x, y, color=HULLS[number], lw=2)
		start = nodes[node['fid']].geometry().asPoint()
		ax.plot(start.x() - EAST, start.y() - NORTH, 'o', ms=10, color=HULLS[number], mec=GROUND, mew=2, zorder=5)
		ax.text(sum((min(x), max(x))) / 2, min(y) - 14, '%.1f ha, %d streets' % (hull['area'] / 10000, node['nc_r300']), ha='center', va='top', fontsize=11)
	figure.subplots_adjust(left=0.02, right=0.98, top=0.93, bottom=0.01, hspace=0.27, wspace=0.05)
	figure.savefig(PICTURE, dpi=110, facecolor=GROUND)


def example_nodes(outputs):
	"""For both hulls of the last map: the street of that road with the largest hull."""
	names = {f['fid']: f['name'] for f in outputs['OUTPUT_STREETS'].getFeatures()}
	return [max((f for f in outputs['OUTPUT_SEGMENTS'].getFeatures() if names[f['fid']] == name),
		key=lambda f: f['convexHullArea_r300']) for name in HULLS_OF]


def print_table(outputs):
	fields = ('name', 'length', 'degree', 'td_rn', 'nc_rn', 'integration', 'nach_rn', 'ach_rn', 'nain_rn', 'weak_point', 'neighbourhood',
		'nc_r300', 'convexHullArea_r300')
	print('fid', *fields, sep='\t')
	for street in sorted(outputs['OUTPUT_STREETS'].getFeatures(), key=lambda f: -f['integration']):
		print(street['fid'], *('%.3f' % v if isinstance(v, float) else v for v in (street[n] for n in fields)), sep='\t')
	print('hulls on the last map:', [(f['fid'], f['convexHullArea_r300']) for f in example_nodes(outputs)], flush=True)


def main():
	from qgis.core import QgsApplication
	application = QgsApplication([], False)
	application.initQgis()
	sys.path.append('/usr/share/qgis/python/plugins')  # QGIS Processing
	from processing.core.Processing import Processing
	Processing.initialize()
	from graphvdanalytica.graphvdanalytica_provider import GraphVDAnalyticaProvider
	provider = GraphVDAnalyticaProvider()
	application.processingRegistry().addProvider(provider)
	outputs = run(write_streets())
	print_table(outputs)
	draw(outputs)
	sys.stdout.flush()
	os._exit(0)  # QGIS may crash when Python takes it apart


if __name__ == '__main__':
	main()
