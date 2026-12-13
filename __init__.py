# -*- coding: utf-8 -*-
"""GraphVDAnalytica, a QGIS plugin: graph analysis of street networks. QGIS loads it from here.

Copyright (C) 2026 Marius Ivaskevicius <frontonas@gmail.com>

This program is free software; you can redistribute it and/or modify it under the terms of the GNU General Public
License as published by the Free Software Foundation; either version 2 of the License, or (at your option) any later
version.
"""


def classFactory(iface):
	"""Called by QGIS to make the plugin. iface: QgisInterface, not needed."""
	from .graphvdanalytica import GraphVDAnalyticaPlugin
	return GraphVDAnalyticaPlugin()
