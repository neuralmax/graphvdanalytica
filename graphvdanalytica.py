# -*- coding: utf-8 -*-
"""The plugin as QGIS sees it: it adds the Processing provider and takes it away again.

Copyright (C) 2026 Marius Ivaskevicius <frontonas@gmail.com>

This program is free software; you can redistribute it and/or modify it under the terms of the GNU General Public
License as published by the Free Software Foundation; either version 2 of the License, or (at your option) any later
version.
"""

from qgis.core import QgsApplication

from .graphvdanalytica_provider import GraphVDAnalyticaProvider


class GraphVDAnalyticaPlugin:

	def __init__(self):
		self.provider = None

	def initProcessing(self):
		"""Also called on its own by qgis_process, which has no window."""
		self.provider = GraphVDAnalyticaProvider()
		QgsApplication.processingRegistry().addProvider(self.provider)

	def initGui(self):
		self.initProcessing()

	def unload(self):
		QgsApplication.processingRegistry().removeProvider(self.provider)
