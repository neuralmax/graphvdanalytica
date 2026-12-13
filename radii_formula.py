# -*- coding: utf-8 -*-
"""Radii formulas: how far each round of the graph analysis and of the service area hulls reaches.

A formula limits the cost of a route, e.g. "d + a / 90 * 100 <= 1000" or "n < 10". Its variables are counted along the
route:
  d  distance, in map units
  a  degrees turned at crossroads (0 straight on, 90 a right angle, 180 a U-turn)
  n  crossroads passed
A crossroad is where 3 or more road segments meet; a bend, or one road continuing another, passes nothing.
Comparisons can be joined: "d <= 1000 and n < 10" (one route has to stay within both limits), "d <= 400 or n <= 2" (one
of them is enough), with brackets as needed. The whole network is no formula: it is always calculated (WHOLE_NETWORK).

How it is worked out: going along a street costs (cost of d) * metres, passing a crossroad costs the formula with
n = 1, a = the turn made there and d = 0, and the costs are added up along the route. For that to be the same as the
formula on the whole route, d and n must count in proportion; the formula may do with the turn of one crossroad what
it likes, e.g. if(a > 45, 30, 0).
"""

from qgis.core import (
	QgsExpression, QgsExpressionContext, QgsExpressionNode, QgsExpressionNodeBinaryOperator,
	QgsExpressionNodeUnaryOperator, QgsFeature, QgsField, QgsFields)
from qgis.PyQt.QtCore import QVariant

DEFAULT_RADII = 'd + a / 90 * 100 <= 1000; n <= 10'
VARIABLES = ('n', 'a', 'd')
BELOW = 2e-6  # cost < limit is cost <= limit less this, more than the 1e-6 that the searches allow for rounding


def split_formulas(text):
	"""The formulas in a text: separated by ; or new lines, empty ones left out."""
	return [part.strip() for part in (text or '').replace('\n', ';').split(';') if part.strip()]


def join_formulas(formulas):
	return '; '.join(formula.strip() for formula in formulas if formula.strip())


def parse_radii(text):
	"""The formulas of a text, [RadiusFormula]. ValueError, saying what is wrong, when one is not valid."""
	radii = []
	for formula in split_formulas(text):
		if any(formula == radius.text for radius in radii):
			continue
		radius = RadiusFormula(formula)
		radius.label = _free_label(radius.label, {other.label for other in radii})
		radii.append(radius)
	return radii


def rounds(text):
	"""All rounds of the graph analysis: the whole network, then the formulas of a text."""
	return [WHOLE_NETWORK] + parse_radii(text)


def _free_label(name, taken):
	"""Name of a round, used in field names; when another round has it already, with a number: r1000_2."""
	label, number = name, 1
	while label in taken:
		number += 1
		label = '%s_%d' % (name, number)
	return label


def _number_text(number):
	return str(int(number)) if number.is_integer() else repr(number).replace('.', '_').replace('-', '_')


class WholeNetwork:
	"""The round without a limit."""
	text, label, whole, is_distance, metres, alternatives = 'whole network', 'rn', True, False, None, ()

	def report(self):
		return None


WHOLE_NETWORK = WholeNetwork()


class RadiusFormula:
	"""One round with a limit.

	text: the formula; label: its name in the fields (r1000)
	alternatives: [[Limit, ...], ...]: a route stays inside while it keeps every limit of at least one of these lists
	is_distance: only a distance counts, and metres is that radius in map units, whatever unit the formula uses
	"""
	whole = False

	def __init__(self, text):
		self.text = text
		root = QgsExpression(text)
		if root.hasParserError():
			raise ValueError('"%s" does not parse: %s' % (text, root.parserErrorString().strip()))
		unknown = sorted(name for name in root.referencedColumns() if name.lower() not in VARIABLES)
		if unknown:
			raise ValueError('"%s" uses %s; the variables are n, a and d' % (text, ', '.join(unknown)))
		self.limits = []  # in the order they are written
		self._numbers = []
		self.alternatives = self._read(root.rootNode())
		self.label = 'r' + '_'.join(_number_text(number) for number in self._numbers)
		only = self.limits[0] if len(self.limits) == 1 else None
		self.is_distance = only is not None and only.is_distance
		self.metres = only.bound if self.is_distance else None

	def _read(self, node):
		"""The alternatives of a part of the formula."""
		operator = QgsExpressionNodeBinaryOperator
		op = node.op() if node.nodeType() == QgsExpressionNode.ntBinaryOperator else None
		if op in (operator.boAnd, operator.boOr):
			left, right = self._read(node.opLeft()), self._read(node.opRight())
			if op == operator.boOr:
				return left + right
			return [a + b for a in left for b in right]
		if node.nodeType() == QgsExpressionNode.ntUnaryOperator and node.op() == QgsExpressionNodeUnaryOperator.uoNot:
			raise ValueError('"%s": not cannot be used; turn the comparison round, n <= 3 instead of not (n > 3)' % self.text)
		if op in (operator.boEQ, operator.boNE):
			raise ValueError('"%s": compare with <= or <, the reach needs a limit' % self.text)
		if op not in (operator.boLE, operator.boLT, operator.boGE, operator.boGT):
			part = node.dump()
			if not QgsExpression(part).referencedColumns():
				raise ValueError('"%s" uses none of n, a and d; for a radius of that many metres write d <= %s' % (part, part))
			raise ValueError('"%s" has no limit; compare it with one, e.g. n <= 10 or d <= 1000. The whole network needs no '
				'formula, it is always calculated' % part)
		cost, limit = node.opLeft(), node.opRight()
		upper = op in (operator.boLE, operator.boLT)
		if not cost.referencedColumns() and limit.referencedColumns():  # 1000 >= d
			cost, limit, upper = limit, cost, not upper
		number = self._read_number(limit.dump())
		if not upper:
			raise ValueError('"%s": %s gives only the smallest value, the reach needs a largest one; use <= or <'
				% (self.text, node.dump()))
		self._numbers.append(number)
		self.limits.append(Limit(self.text, cost.dump(), number, strict=op in (operator.boLT, operator.boGT)))
		return [[self.limits[-1]]]

	def _read_number(self, text):
		limit = QgsExpression(text)
		value = None if limit.referencedColumns() else limit.evaluate()
		try:
			return float(value)
		except (TypeError, ValueError):
			raise ValueError('"%s": one side of every comparison, the limit, must be a number' % self.text)

	def report(self):
		"""Info line about turns that gave no number or a negative cost, or None when all were fine."""
		lines = [line for line in (limit.report() for limit in self.limits) if line]
		return 'Radii formula %s: %s' % (self.label, '; '.join(lines)) if lines else None


class Limit:
	"""One comparison of a formula: cost <= limit.

	per_metre: cost of one map unit. Calling it with the turn (degrees) gives the cost of passing a crossroad.
	is_distance: only distance counts. bound: the limit, for a distance in map units.
	"""

	def __init__(self, text, cost, limit, strict=False):
		self.text, self.limit = text, limit
		self._costs = {}  # turn -> cost
		self.no_number = self.negative = 0
		self._expression = QgsExpression(cost)
		used = {name.lower() for name in self._expression.referencedColumns()}
		if not used:
			raise ValueError('"%s": %s uses none of n, a and d' % (text, cost))
		self._feature_fields = QgsFields()
		for name in VARIABLES:
			self._feature_fields.append(QgsField(name, QVariant.Double))
		self._context = QgsExpressionContext()
		self._context.setFields(self._feature_fields)
		self._expression.prepare(self._context)
		self.per_metre = 0.0
		self._check(used)
		if (self.per_metre > 0 or strict) and not limit > 0:
			raise ValueError('"%s": the limit must be above 0' % text)
		if limit < 0:
			raise ValueError('"%s": the limit must not be below 0' % text)
		if strict:
			self.limit -= BELOW
		self.is_distance = self.per_metre > 0 and not used & {'n', 'a'}
		self.bound = self.limit / self.per_metre if self.is_distance else self.limit

	def _value(self, n, a, d):
		"""The cost for these values; None when it gives no number."""
		feature = QgsFeature(self._feature_fields)
		feature.setAttributes([float(n), float(a), float(d)])
		self._context.setFeature(feature)
		value = self._expression.evaluate(self._context)
		if self._expression.hasEvalError() or value is None or str(value) == 'NULL':
			return None
		try:
			return float(value)
		except (TypeError, ValueError):
			return None

	def _check(self, used):
		"""Find the cost of a metre, and refuse what cannot be added up along a route."""
		value = lambda n, a, d: self._value(n, a, d) or 0.0  # noqa: E731
		if abs(value(0, 0, 0)) > 1e-9:
			raise ValueError('"%s": the cost must be 0 where n, a and d are 0, it is %g; to count something at every '
				'crossroad multiply it by n' % (self.text, value(0, 0, 0)))
		near = lambda x, y: abs(x - y) <= 1e-6 * max(1.0, abs(x), abs(y))  # noqa: E731
		turns = (0.0, 20.0, 60.0, 90.0, 130.0, 180.0)
		if 'd' in used:
			self.per_metre = value(0, 0, 1000) / 1000.0
			if self.per_metre < 0:
				raise ValueError('"%s": the cost of distance is negative' % self.text)
			for a in turns:
				if self._value(1, a, 0) is None:  # no number at this turn: counts as 0, see __call__
					continue
				for d in (1.0, 250.0, 5000.0):
					if not near(value(1, a, d), value(1, a, 0) + self.per_metre * d):
						raise ValueError('"%s": d must count in proportion to the distance, e.g. d / 80 + a; it cannot be '
							'squared, multiplied by a or n, or used in a condition' % self.text)
		if 'n' in used:
			for a in turns:
				one = value(1, a, 0) - value(0, a, 0)
				if any(not near(value(n, a, 0), value(0, a, 0) + n * one) for n in (2, 5, 20)):
					raise ValueError('"%s": n must count in proportion to the crossroads passed, e.g. 30 * n; it cannot be '
						'squared or used in a condition' % self.text)

	def __call__(self, angle, size=None):
		"""Cost of passing a crossroad with this turn (degrees). No number and negative costs count as 0."""
		if angle not in self._costs:
			value = self._value(1, angle, 0)
			if value is None:
				self.no_number += 1
			elif value < 0:
				self.negative += 1
			self._costs[angle] = max(0.0, value or 0.0)
		return self._costs[angle]

	def report(self):
		"""About turns that gave no number or a negative cost, or None when all were fine."""
		if not (self.no_number or self.negative):
			return None
		return 'no number for %d and negative for %d of %d different turns, used 0' % (
			self.no_number, self.negative, len(self._costs))
