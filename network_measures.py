# -*- coding: utf-8 -*-
"""Measures of every node of a networkx graph, whole network, one link = one step.

The values are those of networkx (closeness_centrality, betweenness_centrality not normalised), but one search
from every node gives them all, many nodes at once with numpy instead of one by one in Python.

How: Brandes' algorithm, step by step outwards. A "visit" is a pair (search, node), kept as one number
search * n + node. Every round follows all links of the visits found in the round before; the links that reach a
node for the first time, or by another equally short path, are kept. Going back over the kept links, farthest
first, adds up the paths that pass every node.
"""

from collections import defaultdict
from types import SimpleNamespace

import networkx as nx
import numpy as np

from .vda_core import depth_entropies, eigenvector_centrality

VISITS_AT_ONCE = 1000000  # nodes and links looked at together; limits the memory used


def network_measures(graph, is_canceled=lambda: False, progress=lambda fraction: None, at_once=None):
	"""Measures of every node as {node: value}, or None when canceled:

	degree, closeness, eigenvector
	total_depth          sum of the fewest steps to every node it can reach
	node_count           nodes it can reach, itself included
	entropy, relativised_entropy  of its depth distribution (see vda_core.depth_entropies)
	choice               pairs of other nodes whose shortest paths pass it, split when tied
	weak_point           nodes cut off when it is closed (see weak_points)
	neighbourhood        number of its group (see neighbourhoods); modularity (one number): how clear the groups are,
	                     0 as by chance, above about 0.3 clear
	square_clustering    share of the possible squares at this node that are there (networkx)

	at_once: how many nodes to search from together (default: as VISITS_AT_ONCE allows).
	"""
	nodes = list(graph.nodes)
	n = len(nodes)
	measures = SimpleNamespace(degree=dict(graph.degree()), eigenvector=eigenvector_centrality(graph))
	links = nx.to_scipy_sparse_array(graph, nodelist=nodes, format='csr', weight=None) if n else None
	total_depth, node_count = np.zeros(n, dtype=np.int64), np.ones(n, dtype=np.int64)
	entropy, relativised = np.zeros(n), np.zeros(n)
	choice = np.zeros(n)
	if at_once is None:
		at_once = max(1, VISITS_AT_ONCE // (n + links.nnz)) if n else 1
	for start in range(0, n, at_once):
		if is_canceled():
			return None
		sources = np.arange(start, min(n, start + at_once))
		found = _search(links, sources)
		depths = np.arange(found.counts.shape[1])
		total_depth[sources] = found.counts @ depths
		node_count[sources] = found.counts.sum(axis=1)
		for source, counts in zip(sources, found.counts):
			entropy[source], relativised[source] = depth_entropies(np.trim_zeros(counts, 'b').tolist())
		choice += found.passing
		progress(min(1.0, (start + at_once) / n))
	# as networkx: in a graph of several pieces a node of a small piece gets less (Wasserman and Faust)
	others = node_count - 1
	closeness = np.zeros(n)
	reaches = others > 0
	closeness[reaches] = others[reaches] / total_depth[reaches] * (others[reaches] / (n - 1))
	for name, values in (('closeness', closeness), ('total_depth', total_depth), ('node_count', node_count),
			('entropy', entropy), ('relativised_entropy', relativised), ('choice', choice / 2)):  # pairs from both ends
		setattr(measures, name, dict(zip(nodes, values.tolist())))
	number = {node: i for i, node in enumerate(nodes)}
	measures.weak_point = dict(zip(nodes, weak_points(n, [(number[a], number[b]) for a, b in graph.edges()])[0]))
	measures.neighbourhood = neighbourhoods(graph)
	groups = defaultdict(set)
	for node, group in measures.neighbourhood.items():
		groups[group].add(node)
	measures.modularity = nx.community.modularity(graph, groups.values()) if graph.number_of_edges() else 0.0
	measures.square_clustering = nx.square_clustering(graph) if n else {}
	return measures


def neighbourhoods(graph):
	"""{node: number of its group}: groups of nodes linked more to each other than to the rest (networkx
	louvain_communities). 1 is the largest. Louvain may leave a group in pieces; every piece is a group then. It starts
	from a fixed random number, so the same network always gets the same groups."""
	if not graph:
		return {}
	place = {node: i for i, node in enumerate(graph)}
	groups = [piece for group in nx.community.louvain_communities(graph, seed=1)
		for piece in nx.connected_components(graph.subgraph(group))]
	groups.sort(key=lambda group: (-len(group), min(place[node] for node in group)))
	found = {node: number for number, group in enumerate(groups, 1) for node in group}
	return {node: found[node] for node in graph}


def weak_points(count, links):
	"""What closing one node, or one link, does: (value of every node, value of every link).

	The value is how many nodes are cut off from the largest part that is left; 0 when all stay connected. Nodes are
	0 .. count - 1, links [(a, b)]; there may be several between the same nodes. Above 0 are the articulation points and
	the bridges of networkx. Tarjan's search: a branch that has no other way back hangs on the node (or link) it
	starts from, and only its size has to be known.
	"""
	ways = [[] for _ in range(count)]
	for number, (a, b) in enumerate(links):
		if a != b:
			ways[a].append((b, number))
			ways[b].append((a, number))
	node_value, link_value = [0] * count, [0] * len(links)
	found, back, size = [None] * count, [0] * count, [1] * count  # when found, earliest node its branch gets back to
	for root in range(count):
		if found[root] is not None:
			continue
		found[root] = back[root] = 0
		order, came_by, parent = [root], {root: None}, {}
		branches = defaultdict(list)  # node -> sizes of the branches that hang on it alone
		hanging = []  # (link, size of the branch behind it)
		stack = [(root, iter(ways[root]))]
		while stack:
			node, rest = stack[-1]
			for other, link in rest:
				if link == came_by[node]:
					continue
				if found[other] is None:
					found[other] = back[other] = len(order)
					order.append(other)
					came_by[other], parent[other] = link, node
					stack.append((other, iter(ways[other])))
					break
				back[node] = min(back[node], found[other])
			else:
				stack.pop()
				if node != root:
					up = parent[node]
					size[up] += size[node]
					back[up] = min(back[up], back[node])
					if back[node] >= found[up]:
						branches[up].append(size[node])
					if back[node] > found[up]:
						hanging.append((came_by[node], size[node]))
		for node, sizes in branches.items():
			others = len(order) - 1
			node_value[node] = others - max(max(sizes), others - sum(sizes))
		for link, behind in hanging:
			link_value[link] = min(behind, len(order) - behind)
	return node_value, link_value


def _search(links, sources):
	"""Search from every source at once: counts (source, depth) -> nodes; passing: for every node, the paths that
	pass it, over all these sources."""
	n, k = links.shape[0], len(sources)
	first, degree, neighbours = links.indptr[:-1].astype(np.int64), np.diff(links.indptr), links.indices
	depth = np.full(k * n, -1, dtype=np.int32)
	place = np.zeros(k * n, dtype=np.int64)  # where a visit stands in its round
	visits = np.arange(k, dtype=np.int64) * n + sources
	depth[visits] = 0
	place[visits] = np.arange(k)
	paths = np.ones(k)
	rounds = [(visits, paths, None, None)]  # visits, shortest paths to each, kept links: from and to (as places)
	counts = [np.ones(k, dtype=np.int64)]
	while True:
		step = len(rounds)
		node = visits % n
		links_of = degree[node]
		origin = np.repeat(np.arange(len(visits)), links_of)
		# positions of the links of every visit in neighbours: its first one, then the next ones
		position = np.arange(len(origin)) + np.repeat(first[node] - (np.cumsum(links_of) - links_of), links_of)
		reached = np.repeat(visits - node, links_of) + neighbours[position]
		new = reached[depth[reached] < 0]
		if len(new) == 0:
			break
		depth[new] = step
		place[new] = np.arange(len(new))
		new = new[place[new] == np.arange(len(new))]  # each once, however many links reach it
		place[new] = np.arange(len(new))
		kept = depth[reached] == step
		origin, target = origin[kept], place[reached[kept]]
		paths = np.bincount(target, weights=paths[origin], minlength=len(new))
		visits = new
		rounds.append((visits, paths, origin, target))
		search = visits // n
		counts.append(np.bincount(search, minlength=k))
	passing = np.zeros(n)
	below = np.zeros(len(visits))
	for step in range(len(rounds) - 1, 0, -1):
		visits, paths, origin, target = rounds[step]
		node = visits % n
		passing += np.bincount(node, weights=below, minlength=n)
		before, paths_before = rounds[step - 1][:2]
		share = paths_before[origin] / paths[target]
		below = np.bincount(origin, weights=share * (1.0 + below)[target], minlength=len(before))
	return SimpleNamespace(counts=np.array(counts).T, passing=passing)
