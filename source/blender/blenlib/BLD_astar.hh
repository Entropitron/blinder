/* SPDX-FileCopyrightText: 2014 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 * \brief An implementation of the A* (AStar) algorithm to solve shortest path problem.
 */

#include "BLD_listBase.h"

#include "BLD_bitmap.hh"

namespace blinder {

/* -------------------------------------------------------------------- */

struct BLD_AStarGNLink {
  int nodes[2];
  float cost;

  void *custom_data;
};

struct BLD_AStarGNode {
  ListBaseT<LinkData> neighbor_links;

  void *custom_data;
};

struct BLD_AStarSolution {
  /* Final 'most useful' data. */
  /**
   * Number of steps (i.e. walked links) in path
   * (nodes num, including start and end, is steps + 1).
   */
  int steps;
  /** Store the path, in reversed order (from destination to source node), as indices. */
  int *prev_nodes;
  /** Indices are nodes' ones, as prev_nodes, but they map to relevant link. */
  BLD_AStarGNLink **prev_links;

  void *custom_data;

  /* Mostly runtime data. */
  BLD_bitmap *done_nodes;
  float *g_costs;
  int *g_steps;

  struct MemArena *mem; /* Memory arena. */
};

struct BLD_AStarGraph {
  int node_num;
  BLD_AStarGNode *nodes;

  void *custom_data;

  struct MemArena *mem; /* Memory arena. */
};

/**
 * Initialize a node in A* graph.
 *
 * \param custom_data: an opaque pointer attached to this link,
 * available e.g. to cost callback function.
 */
void BLD_astar_node_init(BLD_AStarGraph *as_graph, int node_index, void *custom_data);
/**
 * Add a link between two nodes of our A* graph.
 *
 * \param cost: The 'length' of the link
 * (actual distance between two vertices or face centers e.g.).
 * \param custom_data: An opaque pointer attached to this link,
 * available e.g. to cost callback function.
 */
void BLD_astar_node_link_add(
    BLD_AStarGraph *as_graph, int node1_index, int node2_index, float cost, void *custom_data);
/**
 * \return The index of the other node of given link.
 */
int BLD_astar_node_link_other_node(BLD_AStarGNLink *lnk, int idx);

/**
 * Initialize a solution data for given A* graph. Does not compute anything!
 *
 * \param custom_data: an opaque pointer attached to this link, available e.g.
 * to cost callback function.
 *
 * \note BLD_AStarSolution stores nearly all data needed during solution compute.
 */
void BLD_astar_solution_init(BLD_AStarGraph *as_graph,
                             BLD_AStarSolution *as_solution,
                             void *custom_data);
/**
 * Clear given solution's data, but does not release its memory.
 * Avoids having to recreate/allocate a memory-arena in loops, e.g.
 *
 * \note This *has to be called* between each path solving.
 */
void BLD_astar_solution_clear(BLD_AStarSolution *as_solution);
/**
 * Release the memory allocated for this solution.
 */
void BLD_astar_solution_free(BLD_AStarSolution *as_solution);

/**
 * Callback computing the current cost (distance) to next node,
 * and the estimated overall cost to destination node
 * (A* expects this estimation to always be less or equal than actual shortest path
 * from next node to destination one).
 *
 * \param link: the graph link between current node and next one.
 * \param node_idx_curr: current node index.
 * \param node_idx_next: next node index.
 * \param node_idx_dst: destination node index.
 */
using astar_f_cost = float (*)(BLD_AStarGraph *as_graph,
                               BLD_AStarSolution *as_solution,
                               BLD_AStarGNLink *link,
                               int node_idx_curr,
                               int node_idx_next,
                               int node_idx_dst);

/**
 * Initialize an A* graph. Total number of nodes must be known.
 *
 * Nodes might be e.g. vertices, faces, ... etc.
 *
 * \param custom_data: an opaque pointer attached to this link,
 * available e.g. to cost callback function.
 */
void BLD_astar_graph_init(BLD_AStarGraph *as_graph, int node_num, void *custom_data);
void BLD_astar_graph_free(BLD_AStarGraph *as_graph);
/**
 * Solve a path in given graph, using given 'cost' callback function.
 *
 * \param max_steps: maximum number of nodes the found path may have.
 * Useful in performance-critical usages.
 * If no path is found within given steps, returns false too.
 * \return true if a path was found, false otherwise.
 */
bool BLD_astar_graph_solve(BLD_AStarGraph *as_graph,
                           int node_index_src,
                           int node_index_dst,
                           astar_f_cost f_cost_cb,
                           BLD_AStarSolution *r_solution,
                           int max_steps);

}  // namespace blinder
