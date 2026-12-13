# -*- coding: utf-8 -*-
"""Distance field of the Processing dialog with the unit as plain text, and nothing while the unit is unknown.

It is the standard QGIS field without its '<unknown>' text and without its list of units, so the number is
always in the units of the layer. Processing finds DistanceWidgetWrapper by its name in the metadata of the distance parameters
(graphvdanalytica_algorithm.py), in the normal and the batch dialog.
"""

from processing.gui.wrappers import dialogTypes
from qgis.core import QgsUnitTypes
from qgis.gui import QgsGui, QgsProcessingGui
from qgis.PyQt.QtWidgets import QComboBox, QLabel


class DistanceWidgetWrapper:
	"""Calling it gives the QGIS wrapper itself: its class cannot be extended in Python, so two methods of the
	object are replaced."""

	def __new__(cls, parameter, dialog, row=0, col=0):
		dialog_type = dialogTypes.get(type(dialog).__name__, QgsProcessingGui.Standard)
		wrapper = QgsGui.processingGuiRegistry().createParameterWidgetWrapper(parameter, dialog_type)
		wrapper.setDialog(dialog)
		create_widget, post_initialize = wrapper.createWrappedWidget, wrapper.postInitialize

		def create_wrapped_widget(context):
			widget = create_widget(context)
			tidy_unit(widget)
			return widget

		def connect(wrappers):
			post_initialize(wrappers)  # QGIS connects to the layer field here, so it writes the unit before us
			for other in wrappers:
				if other.parameterDefinition().name() == parameter.parentParameterName():
					other.widgetValueHasChanged.connect(lambda *_: tidy_unit(wrapper.wrappedWidget()))
			tidy_unit(wrapper.wrappedWidget())

		wrapper.createWrappedWidget, wrapper.postInitialize = create_wrapped_widget, connect
		return wrapper


def tidy_unit(widget):
	"""Empty the unit label when it says that the unit is unknown, and show it in place of the list of units. QGIS
	sets the label and the list to the unit of the layer at every change of layer, just before this."""
	unknown = QgsUnitTypes.toString(QgsUnitTypes.DistanceUnknownUnit)  # in the language of QGIS
	if widget is None:
		return
	labels = widget.findChildren(QLabel)
	for label in labels:
		if label.text() == unknown:
			label.clear()
	for units in widget.findChildren(QComboBox):
		if not units.isHidden():
			units.hide()
			for label in labels:
				if label.text() == units.currentText():
					label.show()
