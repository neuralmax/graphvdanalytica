# -*- coding: utf-8 -*-
"""The Formula field of the Processing dialog: an editable drop-down with the standard formulas
that fit the chosen graph type, then the fields its nodes will have, and the expression builder button.

Processing finds FormulaWidgetWrapper by its name in the metadata of the Formula parameter
(graphvdanalytica_algorithm.py), in the normal and the batch dialog. The Model Designer does not use
it and shows the standard QGIS widget. The value is always the expression text.
"""

from processing.gui.wrappers import WidgetWrapper
from processing.tools import dataobjects
from qgis.core import (
	QgsApplication,
	QgsCoordinateReferenceSystem,
	QgsExpression,
	QgsExpressionContext,
	QgsExpressionContextUtils,
	QgsFields,
	QgsMemoryProviderUtils,
	QgsProcessingFeatureSourceDefinition,
	QgsProcessingUtils,
	QgsProperty,
	QgsVectorLayer,
	QgsWkbTypes,
)
from qgis.gui import QgsExpressionBuilderDialog
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QToolButton, QWidget

from .graphvdanalytica_algorithm import analysis_fields, hull_size_radii
from .radii_formula import WHOLE_NETWORK, rounds
from .ss_functions import ANGULAR_FORMULAS, STANDARD_FORMULAS, standard_formulas
from .vda_core import GRAPH_NODE

RESULT_FIELD = 'FORMULA_FIELD'  # parameter that names the field the result is written to
FIELD_PARAMETERS = ('INPUT', 'GRAPH_TYPE', 'RADII_FORMULA', 'TOGGLE_CALCULATE_HULLS', 'ENUM_HULL_CENTER')  # they decide which fields the nodes have


class FormulaComboBox(QComboBox):
	"""Editable list that the mouse wheel does not change while the dialog is scrolled."""

	def wheelEvent(self, event):
		event.ignore()


class FormulaWidgetWrapper(WidgetWrapper):

	def createWidget(self):
		self.layer = None
		self.result_wrapper = None
		self.field_wrappers = {}
		self.context = dataobjects.createContext()

		self.combo = FormulaComboBox()
		self.combo.setEditable(True)
		self.combo.setInsertPolicy(QComboBox.NoInsert)
		self.combo.setCompleter(None)  # typing 'int...' must not become the name of a formula
		self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
		self.combo.lineEdit().setPlaceholderText(self.tr('Pick a standard formula or type an expression'))
		self.combo.activated.connect(self.picked)
		self.combo.editTextChanged.connect(lambda _: self.widgetValueHasChanged.emit(self))
		self.fill()

		button = QToolButton()
		button.setIcon(QgsApplication.getThemeIcon('/mIconExpression.svg'))
		button.setToolTip(self.tr('Open the expression builder'))
		button.clicked.connect(self.open_builder)

		widget = QWidget()
		layout = QHBoxLayout(widget)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.addWidget(self.combo, 1)
		layout.addWidget(button)
		return widget

	def node_fields(self):
		"""The fields (QgsFields) the nodes will have with what is chosen in the dialog now."""
		values = {name: wrapper.parameterValue() for name, wrapper in self.field_wrappers.items()}
		try:
			radii = rounds(str(values.get('RADII_FORMULA') or ''))
		except ValueError:  # still being typed
			radii = [WHOLE_NETWORK]
		try:
			graph_type = int(values.get('GRAPH_TYPE') or 0)
		except (TypeError, ValueError):  # data defined
			graph_type = 0
		try:
			hull_center = int(values.get('ENUM_HULL_CENTER', GRAPH_NODE))
		except (TypeError, ValueError):  # data defined
			hull_center = GRAPH_NODE
		hulls = hull_size_radii(graph_type, radii, values.get('TOGGLE_CALCULATE_HULLS', True), hull_center)
		source_fields = self.layer.fields() if self.layer is not None else QgsFields()
		return analysis_fields(graph_type, source_fields, radii, hulls=hulls)

	def fill(self):
		"""Standard formulas that fit, a line, the fields of the nodes; the typed text stays."""
		fields = self.node_fields().names()
		text = self.combo.currentText()
		self.combo.blockSignals(True)
		self.combo.clear()
		for name, _, expression in standard_formulas(fields):
			self.combo.addItem(name, expression)
			self.combo.setItemData(self.combo.count() - 1, expression, Qt.ToolTipRole)
		self.combo.insertSeparator(self.combo.count())
		for field in fields:
			self.combo.addItem(field, QgsExpression.quotedColumnRef(field))
		self.combo.setCurrentIndex(-1)
		self.combo.setEditText(text)
		self.combo.blockSignals(False)

	def picked(self, index):
		"""An entry was chosen: its expression replaces its name in the field."""
		expression = self.combo.itemData(index)
		if expression:
			self.combo.setEditText(expression)
			self.name_result_field(expression)

	def name_result_field(self, expression):
		"""Name the result field after the formula, unless the user gave it a name of their own."""
		if self.result_wrapper is None:
			return
		default = self.result_wrapper.parameterDefinition().defaultValue()
		names = {formula: field for _, field, formula in STANDARD_FORMULAS + ANGULAR_FORMULAS}
		current = self.result_wrapper.parameterValue()
		if not current or current == default or current in names.values():
			self.result_wrapper.setParameterValue(names.get(expression, default), self.context)

	def postInitialize(self, wrappers):
		for wrapper in wrappers:
			name = wrapper.parameterDefinition().name()
			if name == RESULT_FIELD:
				self.result_wrapper = wrapper
			elif name in FIELD_PARAMETERS:
				self.field_wrappers[name] = wrapper
				wrapper.widgetValueHasChanged.connect(self.fields_changed)
		self.fields_changed()

	def fields_changed(self, *_):
		wrapper = self.field_wrappers.get('INPUT')
		layer = wrapper.parameterValue() if wrapper is not None else None
		if isinstance(layer, QgsProcessingFeatureSourceDefinition):  # only selected features
			layer = layer.source
		if isinstance(layer, QgsProperty):
			layer = layer.staticValue()
		if isinstance(layer, str):
			layer = QgsProcessingUtils.mapLayerFromString(layer, self.context) if layer else None
		self.layer = layer if isinstance(layer, QgsVectorLayer) else None
		self.fill()

	def builder(self):
		"""The expression builder, on an empty layer with the fields of the nodes: its Fields and Values are what the
		Formula can use. (The input layer has other fields, and not the measures and hull sizes.)"""
		crs = self.layer.crs() if self.layer is not None else QgsCoordinateReferenceSystem()
		self.nodes = QgsMemoryProviderUtils.createMemoryLayer('graph analysis nodes', self.node_fields(),
			QgsWkbTypes.LineString, crs)  # kept as long as the dialog
		context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(self.nodes))
		dialog = QgsExpressionBuilderDialog(self.nodes, self.combo.currentText(), self.widget, 'generic', context)
		dialog.setWindowTitle(self.tr('Formula'))
		return dialog

	def open_builder(self):
		dialog = self.builder()
		if dialog.exec_():
			self.combo.setEditText(dialog.expressionText())

	def setValue(self, value):
		self.combo.setEditText('' if value is None or str(value) == 'NULL' else str(value))

	def value(self):
		return self.combo.currentText().strip()
