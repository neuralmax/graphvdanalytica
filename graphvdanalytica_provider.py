# -*- coding: utf-8 -*-
"""Processing provider: the GraphVDAnalytica algorithm and its expression functions.

Copyright (C) 2026 Marius Ivaskevicius <frontonas@gmail.com>

This program is free software; you can redistribute it and/or modify it under the terms of the GNU General Public
License as published by the Free Software Foundation; either version 2 of the License, or (at your option) any later
version.
"""

from qgis.core import QgsProcessingProvider

from .graphvdanalytica_algorithm import GraphVDAnalyticaAlgorithm
from .ss_functions import register_functions, unregister_functions


class GraphVDAnalyticaProvider(QgsProcessingProvider):

	def load(self):
		"""Load the algorithm and add the GraphVDAnalytica functions to QGIS expressions."""
		register_functions()
		return super().load()

	def unload(self):
		"""Remove the expression functions again."""
		unregister_functions()

	def loadAlgorithms(self):
		self.addAlgorithm(GraphVDAnalyticaAlgorithm())

	def id(self):
		"""Part of the algorithm id in models and scripts, so it stays as it is."""
		return 'graphvdanalytica'

	def name(self):
		return self.tr('GraphVDAnalytica')
