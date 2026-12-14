# GraphVDAnalytica

A QGIS plugin: graph analysis of street networks, in the Processing Toolbox.

Guide with a worked example: [docs/documentation.md](docs/documentation.md).

## Installing

Developed and tested with QGIS 3.22 on Linux. The plugin is experimental.

1. Install the Python packages it needs, `networkx`, `numpy` and `scipy`, in the Python of QGIS:
   - Windows: open *OSGeo4W Shell* from the Start menu and run `python3 -m pip install networkx scipy`
   - Ubuntu 22.04: `sudo apt install python3-scipy python3-pip`, then `python3 -m pip install --user networkx` (the packaged networkx 2.4 is too old)
   - newer Debian and Ubuntu: `sudo apt install python3-networkx python3-scipy`
2. Download `graphvdanalytica-<version>.zip` from the [releases page](https://github.com/neuralmax/graphvdanalytica/releases). Do not use *Code > Download ZIP* or *Source code (zip)*: their folder has another name, and the plugin does not work under it.
3. In QGIS open *Plugins > Manage and Install Plugins > Install from ZIP* and choose the downloaded file.
4. Tick *GraphVDAnalytica* under *Installed*.

The algorithm is in the *Processing Toolbox*, under *GraphVDAnalytica*. It was tested with networkx 3.4.2, numpy 1.24.3 and scipy 1.8.0; much older versions of networkx lack functions it uses.

## What it does

![One run of the algorithm: street network, buildings and parameters, the steps, and the output layers](docs/algorithm_schematic.png)

**GraphVDAnalytica** analyses a road network (line layer) as a graph: how deep, how integrated and how much through-movement each part of the network has. You choose what the parts are: segments, streets, intersections, buildings or whole roads. The measures follow space syntax theory and agree with depthmapX 0.9.1 and Space Syntax OpenMapping on test networks.

## Steps

- **Islands**: roads not connected to the main network (vertices closer than the network tolerance join) are removed first and written to *Removed islands (roads not connected to the main network)*.
- **Buildings** (only with graph type buildings or hull centre building entrance): each building gets an entrance line to its nearest road, at most the maximum entrance length; the road is split where the entrance meets it.
- **Crossings**: where every road crosses or touches the others.
- **Graph analysis**: the roads become the graph of the chosen graph type and every node gets its measures.
- **Service area hulls** (optional): from every node, everything reachable within the limits of a radii formula. The area and perimeter of its convex hull, for every formula, are added to the node.
- **Formula** (optional): an expression evaluated for every node after all measures.

## Radii formulas

Every formula is one round of the graph analysis and of the hulls: which nodes count for a node, and how far its service area reaches. A formula limits a route, e.g. **d + a / 90 \* 100 <= 1000**. The variables are counted along the route:

- **d**: distance, in map units (in the graph analysis from middle to middle of the segments)
- **a**: turn angle, the degrees turned at crossroads: 0 straight on, 90 a right angle, 180 a U-turn
- **n**: number of crossroads passed (where 3 or more road segments meet; a bend is none)

Limits are written with <= or < and can be joined: with **and** one route has to stay within both, with **or** one of them is enough; brackets work as usual. Examples: d <= 400 (400 m); n < 10 (fewer than 10 crossroads); a <= 180 (at most 180 degrees of turns); d <= 1000 and n <= 10; d <= 400 or n <= 2; d + 30 \* n <= 1000 (a crossroad counts as 30 m); d + if(a > 45, 100, 0) <= 1000 (a sharp turn counts as 100 m); d / 80 + n \* 0.5 <= 10 (minutes on foot, half a minute at every crossroad).

The whole network needs no formula: its measures are always calculated (rn), without hulls. With no formula at all they are the only ones.

The + button adds a formula. The rounds are named after their limits: r1000, with two limits r1000_10; when the name is taken, with a number (r1000_2). The log and the hulls layer say which formula each is. The costs of all crossroads passed are added up, so if(a > 45, ...) looks at one turn at a time; d and n can only be multiplied by a number. In scripts and models the formulas are one text, separated by ; (default d + a / 90 \* 100 <= 1000; n <= 10).

## Graph type

One per run; it decides the nodes and links all measures are worked out on:

- segments: nodes = straight segments of street centrelines, links = the ends where they meet
- streets: nodes = street centrelines between intersections or junctions, links = the intersections
- intersections: nodes = intersections, links = the street segments between them
- buildings: nodes = buildings or other polygons, links = the streets connecting them (by entrances)
- roads: nodes = whole roads as drawn, links = where they cross or touch (whole network only)

Segments and streets: routes travel along them and turning costs the turn angle (90 degrees = 1). Streets join consecutive segments until a junction (3 or more meet) or a dead end, also across the ends of input roads; their turns are measured on the last straight part before the junction. Buildings join their nearest road by an entrance and get the measures of their entrance segment; buildings with no entrance are left out. Roads are counted whole, however many junctions they pass, as in axial analysis: every road crossed is one step.

## Graph analysis: the layers

- *Graph analysis nodes*: one point per node with all its measures: the middle of a segment, street or road, the intersection, or the entrance of the building: the point where its entrance line touches the polygon.
- *Graph analysis links*: one line per link. Where the links are streets, they are the streets: intersections (**node_a** and **node_b**, the fid of the two nodes, **road_fid**, **length**, weak_point) and buildings (every street segment and entrance: road_fid, length, **entrance**, and all values of the building nearest along the streets, **node_fid**: they spread from all buildings at once and stop where they meet). Where nodes only meet (segments, streets, roads), a straight line is made from node_a to node_b.
- *Graph analysis buildings (graph type buildings only)*: the connected buildings with their own attributes and everything their node has.
- *Graph analysis street network (not for graph type buildings)*: the processed street network (no islands), one line per segment, street or whole road, with the attributes of its road and everything its node has; for maps of streets coloured by a measure. With graph type intersections every street is cut into two equal parts, and each part has the values of the intersection it touches (**node_fid**).

## Graph analysis: every graph type

Measures of the graph (networkx), over its nodes and links; one link is one step, always the whole network (rn):

- **degree**: number of nodes it is linked to; **closeness**: (node count - 1) / total depth; **eigenvector**: eigenvector centrality, high when the nodes it is linked to are central (length 1 over all nodes)
- **td_rn**: total depth, the fewest steps to every other node; **nc_rn**: node count, nodes reachable, itself included
- **entropy_rn**, **rel_entropy_rn**: entropy and relativised entropy of its depth distribution, as depthmapX axial analysis
- **convexHullArea**, **convexHullPerimeter**: size of its service area hull, per radii formula (convexHullArea_r1000 ...), when hulls are calculated; see Hull centre
- **ch_rn**: choice (betweenness), the shortest paths between pairs of other nodes that pass it (split when tied); on intersections **ch_steps_rn**
- **weak_point**: how many nodes are cut off from the rest of the network when this one is closed; 0 when all stay connected. With graph type intersections the links, which are streets, have it too: the intersections cut off when the street is closed
- **neighbourhood**: number of its group: nodes linked more to each other than to the rest (Louvain method), 1 is the largest; colour the map by it. The log tells how clear the groups are (modularity, above about 0.3 is clear)
- **square_clustering**: share of the possible squares at this node that are there: 0 in trees with dead ends, higher in grids; made for graph type intersections, in the other types every junction counts as squares too

Segments and streets are linked where they share an end, intersections by the streets between them, roads where they cross or touch. Buildings get the values of their entrance segment in the graph of segments.

## Graph analysis: segments, streets, buildings

Segments and streets: **road_fid** (the road holding most of the length), **length**. Buildings: **building_fid**, **entrance_fid**. Then for every radii formula (rn = whole network, r400 = the limit 400 ...):

- **nc**: node count, segments in the radius; **atd**: angular total depth; **mtd**: metric total depth; **ttd**: topological total depth (steps)
- **ach**: angular choice, ordered pairs of other segments whose angular shortest path passes it; **ach_dmx**: the same counted as depthmapX 0.9.1 tulip does, to compare with its results (only for the whole network and formulas with one limit of d alone)
- **nach**: normalised choice log(ach + 1) / log(atd + 3); **nain**: normalised integration nc^1.2 / atd

The cost of a radii formula is counted on the cheapest route, or along the route the angular search follows (default).

## Graph analysis: intersections

The degree counts the streets meeting there. Per radii formula: nc, ttd, mtd and **ch** (choice by metric shortest paths, split when tied); an intersection is inside when its cheapest route stays within the limit. The first and the last intersection of a route are not passed.

## Graph analysis: roads

The input attributes, plus (measures of the whole network only, besides the hull sizes):

- **edges**: ids of the roads it crosses or touches; **turn_angles**: the smallest turn onto each of them, 0 - 90 degrees
- **entrance**: true for building entrance lines; **source_fid**: the input road a road piece comes from; **building_fid**: the building of an entrance

## Other outputs

- *Removed islands (roads not connected to the main network)*: the input attributes, **component_id** (which island group) and **component_size** (roads in it)
- *Output hulls layer*: one service area hull per node and radii formula: **node_fid**, **road_fid**, **run** (r400, r1000 ..., as in the field names of the graph analysis), its **formula**, **area** and **perimeter**. A flat hull (everything reached is on one line) is drawn as a very thin polygon; its area is 0 and its perimeter the length of the line
- *Output intersection points layer*: one point per crossing, the two roads **fida** and **fidb** and the **angle** between them in degrees (anticlockwise positive)
- *Hull origins*: the points where the service area of each hull starts, with its **node_fid** and **road_fid** as in the hulls layer; several points for a hull that starts from several (all road vertices, intersections). Written when hulls are calculated

## Options

- Hull centre, where each service area starts: road start, road middle, all road vertices (one service area from all of them), intersections (where the road meets other roads; none: road middle), building entrance, graph node (every node has its own hull, starting at its point; default). With graph node (the default) every node has its own hulls, starting where its point is: the middle of a segment, street or road, the intersection, the entrance of the building. Their sizes go to that node, can be used in the Formula (ss_hull_area() is the first formula, ss_hull_area('r1000') or the field "convexHullArea_r1000" any of them) and go on to the street network, the buildings and the links between buildings.
- The other hull centres make one hull per road, and the nodes on that road get its sizes. Intersections are on several roads, so they get none. All road vertices starts one service area from every vertex of the road at once (each vertex once, a stretch reached from two vertices counted once). Intersections does the same from every point where the road crosses or touches another road; a road meeting no other road starts at its middle. Building entrance needs the buildings layer.
- Hulls: streets are cut where the limit runs out; a formula without d takes whole segments. No crossroad is counted where the service area starts.

## Formulas

The Formula is worked out for every node of the graph, from its fields, and written to the *Formula result field*. The list offers the standard formulas that fit the graph type (not the angular ones for roads): Mean depth, Relative asymmetry (RA), Real relative asymmetry (RRA), Integration, Normalised choice, Angular mean depth, Angular integration, Normalised angular choice; then the fields. Picking a formula fills in its expression, which can be edited, and names the result field after it. A formula that needs a field the graph type does not have stops the run before anything is calculated.

The functions in the **GraphVDAnalytica group** of every expression builder (Formula, field calculator) turn the fields into indicators, e.g. ss_integration(ss_mean_depth(ss_total_depth(), ss_node_count()), ss_node_count()), ss_nach(ach, atd), ss_nain(nc, atd), ss_entropy(). Each function's help is shown in the expression builder.

## Affiliation

The presented plugin was conducted as part of the project Creative Interdisciplinary New European Bauhaus – NEB Research Centre. This project has received funding from the Research Council of Lithuania (LMTLT), agreement No: S-A-UEI-23-3.

## Licence

Copyright (C) 2026 Marius Ivaskevicius. GNU General Public License, version 2 or later: see [LICENSE](LICENSE).

