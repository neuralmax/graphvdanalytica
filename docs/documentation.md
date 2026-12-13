# GraphVDAnalytica: documentation

This guide shows how to use the plugin, with one worked example from start to finish. The [README](../README.md) is the reference: it lists every option, layer and field.

- [What the plugin answers](#what-the-plugin-answers)
- [Installing](#installing)
- [Preparing the street network](#preparing-the-street-network)
- [Example: a town and an estate](#example-a-town-and-an-estate)
- [Choosing the graph type](#choosing-the-graph-type)
- [Writing radii formulas](#writing-radii-formulas)
- [Which measure for which question](#which-measure-for-which-question)
- [Writing your own Formula](#writing-your-own-formula)
- [When something looks wrong](#when-something-looks-wrong)

## What the plugin answers

The plugin turns a street network into a graph: things (nodes) and the connections between them (links). It then measures the place of every node in the whole:

- Which streets are easy to reach from everywhere, and which are tucked away?
- Which streets do routes between other places pass through?
- Which streets are the only connection, so that closing one cuts the network in two?
- Which parts of the network belong together?
- How much can be reached within a distance, a number of crossroads or an amount of turning?

Only the shape of the network counts. The plugin knows nothing about traffic, shops or people, unless you bring them in through the [Formula](#writing-your-own-formula).

## Installing

1. Put the folder `graphvdanalytica` in the `python/plugins` folder of your QGIS profile. To find it: *Settings > User Profiles > Open Active Profile Folder*.
2. The plugin needs the Python packages `networkx`, `numpy` and `scipy` in the Python of QGIS: see [how to install them](../README.md#installing).
3. Restart QGIS, open *Plugins > Manage and Install Plugins* and tick *GraphVDAnalytica*. If it is not in the list, allow experimental plugins in the *Settings* of that window.
4. The algorithm is in the *Processing Toolbox*, under *GraphVDAnalytica*. Its functions are in the expression builder, in the group *GraphVDAnalytica*.

It is developed and tested with QGIS 3.22.

## Preparing the street network

The input is one line layer of street centrelines. Three things matter:

- **Coordinates in metres.** Distances are in map units. In a layer in degrees (EPSG:4326), `d <= 300` means 300 degrees, so reproject it first (*Vector > Data Management Tools > Reproject Layer*).
- **A vertex where streets meet.** Streets connect where they have a vertex at the same place. Lines that only cross, with no vertex there, are not connected; that is right for a bridge over a road and wrong for a crossroads. *Split with lines* or *Snap geometries to layer* can repair a drawing.
- **Small gaps.** If ends nearly meet, set *Network tolerance* to a little more than the gap.

Take in more than the area you are interested in. Streets near the edge of the data look more remote than they are, because the streets beyond are missing.

## Example: a town and an estate

### The network

The town is made up. An **old town** with a grid of streets lies to the west, and an **estate** with dead ends to the east. One street, with the bridge, joins them. A short path connects to nothing.

The layer is [example_streets.gpkg](example_streets.gpkg) (16 lines, EPSG:3346), so you can repeat every step.

### The run

Add the layer to QGIS, open *GraphVDAnalytica* in the Processing Toolbox and set:

| Parameter | Value | Why |
|---|---|---|
| Input street network | `streets` | |
| Graph type | streets | one node per street between two junctions: what a map reader calls a piece of street |
| Radii formulas | `d <= 300` | everything within 300 m, besides the whole network, which is always measured |
| Formula | *Integration*, from the list | fills in the expression and names the result field `integration` |

Leave the rest as it is and press *Run*. The log says what was done:

```
Rounds: rn: whole network; r300: d <= 300
Removed islands (roads not connected to the main network): 1 of 16
Weak points: 4 of 36 nodes, closing the worst cuts off 8; neighbourhoods: 5, modularity 0.49
Graph analysis (streets between junctions): 36 streets between junctions, rounds rn, r300, counted along the route
```

- **Rounds** are the names in the field names: `nc_rn` is the node count of the whole network, `nc_r300` the one within 300 m.
- **1 island** was removed: the path that connects to nothing. It is in the layer *Removed islands*.
- **15 lines became 36 streets**, because the long lines are cut at every junction. At the corners of the grid only two streets meet. That is a bend and no junction, so there the pieces on both sides are one street.

### The results

The maps show the layer *Graph analysis street network*, coloured by its fields. Map 6 shows the layer *Output hulls layer* too.

![Six maps of the example: the streets, integration, through-movement, weak points, neighbourhoods and what is within 300 metres of two streets](example_results.png)

Five of the streets in numbers:

| Street | `td_rn` | `integration` | `nach_rn` | `weak_point` | `nc_r300` |
|---|---|---|---|---|---|
| Bridge Street, middle of the old town | 93 | 1.67 | 1.52 | 0 | 22 |
| Market Lane, middle of the old town | 99 | 1.51 | 1.11 | 0 | 21 |
| Bridge Street, the bridge | 104 | 1.40 | 1.69 | 8 | 12 |
| Orchard Road, first part | 125 | 1.08 | 1.60 | 6 | 10 |
| Cherry Close, a dead end | 212 | 0.55 | 0.00 | 0 | 6 |

**Map 2, integration: where is the centre?** The darkest street is Bridge Street in the middle of the old town: all other streets are the fewest steps away from it, 93 steps in total. From Cherry Close it is 212 steps. Integration turns that total into a number that can be compared between networks of different size; higher is more central. Space syntax studies use it to estimate where people tend to come.

**Map 3, through-movement: which streets do routes pass?** `nach_rn` is high where many routes with the least turning pass. The bridge is highest, although it is not the most central street: every route between the two parts has to use it. Dead ends have 0, since no route passes through them. In real cities NACH is between about 0.7 and 1.5; this town is so small that one bridge goes above that.

**Map 4, weak points: what if a street is closed?** If the bridge is closed, 8 streets are cut off, the whole estate. Orchard Road is the only way in for the streets behind it: 6, then 4, then 2. In the old town nothing is cut off, because there is always a way round the block.

**Map 5, neighbourhoods: what belongs together?** The estate is one group (3) and the bridge belongs to the old town side. The four groups inside the old town say little: a regular grid has no natural parts, and the method has to cut it somewhere. The log gives the *modularity*, 0.49 here: above about 0.3 the groups are clear as a whole, but look at the map before giving every border a meaning.

**Map 6, within 300 m: how much can be reached?** From the middle of Market Lane 300 m of walking covers a hull of 11.6 hectares, and 21 streets have their middle within reach (Market Lane itself included). From Cherry Close it is 4.8 hectares and 6 streets: less than half the area and less than a third of the streets. Read the two together: the hull is drawn around everything reached, so it includes land with no street at all.

### Changing the plan

What would a path from the south-east corner of the old town to the end of Apple Close do? Draw it from the corner vertex to the end vertex and run again with the same settings:

| | Before | With the path |
|---|---|---|
| Streets cut off when the bridge is closed | 8 | 0 |
| Weak points | 4 | 2 |
| Integration of Cherry Close | 0.55 | 0.63 |
| `nach_rn` of the bridge | 1.69 | 1.59 |

The estate gets a second way in, the dead ends come a little closer and the bridge loses some of its routes. Comparing plans like this is what the measures are best at: the same network, the same settings and one difference.

### The same from Python

In the Python console of QGIS, with the layer `streets` loaded:

```python
import processing
processing.runAndLoadResults('graphvdanalytica:graphvdanalytica', {
    'INPUT': 'streets',
    'GRAPH_TYPE': 1,  # 0 segments, 1 streets, 2 intersections, 3 buildings, 4 roads
    'RADII_FORMULA': 'd <= 300',
    'FORMULA': 'ss_integration(ss_mean_depth(ss_total_depth(), ss_node_count()), ss_node_count())',
    'FORMULA_FIELD': 'integration',
    'OUTPUT_SEGMENTS': 'TEMPORARY_OUTPUT',  # the nodes, whatever the graph type
    'OUTPUT_STREETS': 'TEMPORARY_OUTPUT',
    'OUTPUT_LINKS': 'TEMPORARY_OUTPUT',
    'OUTPUT_HULLS': 'TEMPORARY_OUTPUT',
    'OUTPUT_ON_SURFACE_POINTS': 'TEMPORARY_OUTPUT',  # hull origins
    'OUTPUT_ISLANDS': 'TEMPORARY_OUTPUT',
    'OUTPUT_INTERSECTION_POINTS': 'TEMPORARY_OUTPUT',
})
```

The town and the maps are made by [make_example.py](make_example.py).

## Choosing the graph type

| Graph type | Take it when | Keep in mind |
|---|---|---|
| segments (default) | you want to compare with depthmapX or other angular segment analysis | the most detailed and the slowest; a bend makes a new segment |
| streets | you want one value per piece of street, as in the example | a winding street counts once, whatever its bends |
| intersections | the question is about junctions, or you want square clustering | distances are along the streets, turning is not counted |
| buildings | the question is about addresses: give a buildings layer too | every building gets the values of its entrance; buildings too far from a street are left out |
| roads | a line in your data is a whole road with a meaning, such as an axial line | measures of the whole network only |

## Writing radii formulas

A radii formula says how far a route may go. `d` is the distance, `a` the degrees turned at crossroads and `n` the number of crossroads passed.

| Formula | Meaning |
|---|---|
| `d <= 400` | 400 m, about five minutes on foot |
| `n <= 3` | at most three crossroads |
| `a <= 180` | at most 180 degrees of turning |
| `d <= 1000 and n <= 10` | both limits have to be kept by one route |
| `d <= 400 or n <= 2` | one of them is enough |
| `d + a / 90 * 100 <= 1000` | 1000 m, where a right-angled turn costs as much as 100 m |

The *+* button adds another one. Each gives its own set of fields and its own hulls, so two or three well-chosen radii are easier to read than ten. A small radius shows local centres, a large one the structure of the city.

## Which measure for which question

| Question | Field | Worked out |
|---|---|---|
| Which nodes are central? | `integration` (Formula *Integration*), `closeness`, `nain_...` | few steps or little turning to all others |
| Where do routes pass? | `nach_...`, `ach_...`, `ch_rn` | routes between all other pairs |
| How much is nearby? | `nc_r...`, `convexHullArea_r...` | nodes and area within the radius |
| What is the only connection? | `weak_point` | nodes cut off when this one is closed |
| What belongs together? | `neighbourhood` | Louvain groups; a name, not a quantity |
| Grid or dead ends? | `square_clustering`, with graph type intersections | share of the possible blocks that are there |
| How well connected is it locally? | `degree` | number of neighbours |

The difference between the first two matters most. A street can be central without being passed much, and the bridge in the example is passed by most routes without being the centre.

For a map, use *Graduated* symbology for quantities and *Categorized* for `neighbourhood`.

## Writing your own Formula

The *Formula* is a QGIS expression, worked out for every node after the measures. The button beside it opens the expression builder, with all fields the nodes will have. Examples:

| Formula | Result |
|---|---|
| `ss_weak_point() / ss_node_count()` | share of the network that is cut off |
| `"nc_r300" / (ss_hull_area('r300') / 10000)` | streets per hectare within 300 m (needs the radii formula `d <= 300`) |
| `if("weak_point" > 0, "nach_rn", 0)` | only the busy streets without an alternative |

A Formula that needs a field that will not be there stops the run before anything is calculated, and the message names the field.

With graph type roads the nodes keep the attributes of the input, so the Formula can use them. With the other types the attributes are in the *street network* layer: use the field calculator there afterwards.

## When something looks wrong

| What you see | Likely cause |
|---|---|
| Much of the network is missing, the log reports many islands | streets do not share vertices where they meet, or small gaps: see [Preparing the street network](#preparing-the-street-network) |
| Every node reaches everything, or only itself | the limit does not fit the map units; check that the layer is in metres |
| Streets near the edge look remote | the data ends there; take in more streets around the area |
| A long street is in many pieces | graph type segments cuts at every bend; use streets |
| Intersections have no hull sizes | a hull centre that makes hulls per road; choose graph node |
| The run takes long | graph type segments with hulls on a large network; switch the hulls off or use streets |
| Hulls with area 0 | everything reached is on one straight line; the limit is small for this network |
