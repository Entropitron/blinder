/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "testing/testing.h"

#include "MEM_guardedalloc.h"

#include "BLD_linklist_lockfree.hh"
#include "BLD_task_c.hh"
#include "BLD_threads.hh"
#include "BLD_utildefines.hh"

namespace blinder {

TEST(LockfreeLinkList, Init)
{
  LockfreeLinkList list;
  BLD_linklist_lockfree_init(&list);
  EXPECT_EQ(list.head, &list.dummy_node);
  EXPECT_EQ(list.tail, &list.dummy_node);
  BLD_linklist_lockfree_free(&list, nullptr);
}

TEST(LockfreeLinkList, InsertSingle)
{
  LockfreeLinkList list;
  LockfreeLinkNode node;
  BLD_linklist_lockfree_init(&list);
  BLD_linklist_lockfree_insert(&list, &node);
  EXPECT_EQ(list.head, &list.dummy_node);
  EXPECT_EQ(list.head->next, &node);
  EXPECT_EQ(list.tail, &node);
  BLD_linklist_lockfree_free(&list, nullptr);
}

TEST(LockfreeLinkList, InsertMultiple)
{
  static const int nodes_num = 128;
  LockfreeLinkList list;
  LockfreeLinkNode nodes[nodes_num];
  BLD_linklist_lockfree_init(&list);
  /* Insert all the nodes. */
  for (LockfreeLinkNode &node : nodes) {
    BLD_linklist_lockfree_insert(&list, &node);
  }
  /* Check head and tail. */
  EXPECT_EQ(list.head, &list.dummy_node);
  EXPECT_EQ(list.tail, &nodes[nodes_num - 1]);
  /* Check rest of the nodes. */
  int node_index = 0;
  for (LockfreeLinkNode *node = BLD_linklist_lockfree_begin(&list); node != nullptr;
       node = node->next, ++node_index)
  {
    EXPECT_EQ(node, &nodes[node_index]);
    if (node_index != nodes_num - 1) {
      EXPECT_EQ(node->next, &nodes[node_index + 1]);
    }
  }
  /* Free list. */
  BLD_linklist_lockfree_free(&list, nullptr);
}

namespace {

struct IndexedNode {
  IndexedNode *next;
  int index;
};

void concurrent_insert(TaskPool *__restrict pool, void *taskdata)
{
  LockfreeLinkList *list = static_cast<LockfreeLinkList *>(BLD_task_pool_user_data(pool));
  CHECK_NOTNULL(list);
  IndexedNode *node = MEM_new_uninitialized<IndexedNode>("test node");
  node->index = POINTER_AS_INT(taskdata);
  BLD_linklist_lockfree_insert(list, reinterpret_cast<LockfreeLinkNode *>(node));
}

}  // namespace

TEST(LockfreeLinkList, InsertMultipleConcurrent)
{
  static const int nodes_num = 655360;
  /* Initialize list. */
  LockfreeLinkList list;
  BLD_linklist_lockfree_init(&list);
  /* Initialize task scheduler and pool. */
  TaskPool *pool = BLD_task_pool_create_suspended(&list, TASK_PRIORITY_HIGH);
  /* Push tasks to the pool. */
  for (int i = 0; i < nodes_num; ++i) {
    BLD_task_pool_push(pool, concurrent_insert, POINTER_FROM_INT(i), false, nullptr);
  }
  /* Run all the tasks. */
  BLD_task_pool_work_and_wait(pool);
  /* Verify we've got all the data properly inserted. */
  EXPECT_EQ(list.head, &list.dummy_node);
  bool *visited_nodes = MEM_new_array_zeroed<bool>(nodes_num, "visited nodes");
  /* First, we make sure that none of the nodes are added twice. */
  for (LockfreeLinkNode *node_v = BLD_linklist_lockfree_begin(&list); node_v != nullptr;
       node_v = node_v->next)
  {
    IndexedNode *node = reinterpret_cast<IndexedNode *>(node_v);
    EXPECT_GE(node->index, 0);
    EXPECT_LT(node->index, nodes_num);
    EXPECT_FALSE(visited_nodes[node->index]);
    visited_nodes[node->index] = true;
  }
  /* Then we make sure node was added. */
  for (int node_index = 0; node_index < nodes_num; ++node_index) {
    EXPECT_TRUE(visited_nodes[node_index]);
  }
  MEM_delete(visited_nodes);
  /* Cleanup data. */
  BLD_linklist_lockfree_free(&list, MEM_delete_void);
  BLD_task_pool_free(pool);
}

}  // namespace blinder
