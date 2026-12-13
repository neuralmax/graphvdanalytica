# -*- coding: utf-8 -*-
"""The Radii formulas field of the Processing dialog: one row per formula, + adds a row and - removes one.

Each row is an editable list with examples. Below the rows it says which rounds the formulas give (the names used in
the output fields) or what is wrong with them. The value is one text, the formulas joined by "; ", and that text is
what the batch dialog shows, in a single line. Processing finds RadiiWidgetWrapper by its name in the metadata of the
parameter (graphvdanalytica_algorithm.py); the Model Designer shows a plain text field.
"""

from types import SimpleNamespace

from processing.gui.wrappers import DIALOG_BATCH, WidgetWrapper
from processing.tools import dataobjects
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QToolButton, QVBoxLayout, QWidget

from .formula_widget import FormulaComboBox
from .radii_formula import join_formulas, parse_radii, split_formulas

EXAMPLES = [  # formula, what it is
	('d <= 1000', '1000 m along the streets'),
	('d + a / 90 * 100 <= 1000', '1000 m, a right angle counts as 100 m'),
	('d + 30 * n <= 1000', '1000 m, every crossroad counts as 30 m'),
	('n <= 10', 'at most 10 crossroads passed'),
	('a <= 180', 'at most 180 degrees of turns'),
	('d <= 1000 and n <= 10', 'one route within both limits'),
	('d <= 400 or n <= 2', 'one of the limits is enough'),
]


class RadiiWidgetWrapper(WidgetWrapper):

	def createWidget(self):
		self.context = dataobjects.createContext()
		self.rows = []
		if self.dialogType == DIALOG_BATCH:
			self.line = QLineEdit()
			self.line.textChanged.connect(self.changed)
			return self.line
		self.line = None
		widget = QWidget()
		layout = QVBoxLayout(widget)
		layout.setContentsMargins(0, 0, 0, 0)
		self.rows_layout = QVBoxLayout()
		layout.addLayout(self.rows_layout)
		self.add_button = QToolButton()
		self.add_button.setText('+')
		self.add_button.setToolTip(self.tr('Add a formula: one more round of the graph analysis and the hulls'))
		self.add_button.clicked.connect(lambda: self.add_row())
		self.status = QLabel()
		self.status.setWordWrap(True)
		bottom = QHBoxLayout()
		bottom.addWidget(self.add_button, 0, Qt.AlignTop)
		bottom.addWidget(self.status, 1)
		layout.addLayout(bottom)
		self.add_row()
		return widget

	def add_row(self, text=''):
		combo = FormulaComboBox()
		combo.setEditable(True)
		combo.setInsertPolicy(QComboBox.NoInsert)
		combo.setCompleter(None)
		combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
		for formula, meaning in EXAMPLES:
			combo.addItem('%s   (%s)' % (formula, self.tr(meaning)), formula)
		combo.setCurrentIndex(-1)
		combo.setEditText(text)
		combo.lineEdit().setPlaceholderText(self.tr('e.g. d <= 1000 and n < 10; d distance, a turn angle, n crossroads passed'))
		combo.activated.connect(lambda index: combo.setEditText(combo.itemData(index)))
		combo.editTextChanged.connect(self.changed)
		remove_button = QToolButton()
		remove_button.setText('−')
		remove_button.setToolTip(self.tr('Remove this formula'))
		box = QWidget()
		layout = QHBoxLayout(box)
		layout.setContentsMargins(0, 0, 0, 0)
		layout.addWidget(combo, 1)
		layout.addWidget(remove_button)
		row = SimpleNamespace(box=box, combo=combo, remove_button=remove_button)
		remove_button.clicked.connect(lambda: self.remove_row(row))
		self.rows.append(row)
		self.rows_layout.addWidget(box)
		self.changed()

	def remove_row(self, row):
		if len(self.rows) > 1:
			self.take_row(row)
			self.changed()

	def take_row(self, row):
		self.rows.remove(row)
		self.rows_layout.removeWidget(row.box)
		row.box.hide()
		row.box.deleteLater()

	def changed(self, *_):
		if self.line is None:
			for row in self.rows:
				row.remove_button.setEnabled(len(self.rows) > 1)
			try:
				names = ', '.join(radius.label for radius in parse_radii(self.value()))
				self.status.setText(self.tr('Names in the output fields: ') + names if names
					else self.tr('No formula: measures of the whole network (rn) only, no hulls'))
				self.status.setStyleSheet('')
			except ValueError as error:
				self.status.setText(str(error))
				self.status.setStyleSheet('color: #c0392b')
		self.widgetValueHasChanged.emit(self)

	def setValue(self, value):
		text = '' if value is None or str(value) == 'NULL' else str(value)
		if self.line is not None:
			self.line.setText(text)
			return
		for row in list(self.rows):
			self.take_row(row)
		for formula in split_formulas(text) or ['']:
			self.add_row(formula)

	def value(self):
		if self.line is not None:
			return self.line.text().strip()
		return join_formulas(row.combo.currentText() for row in self.rows)
