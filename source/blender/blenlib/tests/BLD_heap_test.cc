/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "testing/testing.h"
#include <cstring>

#include "MEM_guardedalloc.h"

#include "BLD_compiler_attrs.hh"
#include "BLD_heap.hh"
#include "BLD_rand_c.hh"
#include "BLD_utildefines.hh"

namespace blinder {

#define SIZE 1024

static void range_fl(float *array_tar, const int size)
{
  float *array_pt = array_tar + (size - 1);
  int i = size;
  while (i--) {
    *(array_pt--) = float(i);
  }
}

TEST(heap, Empty)
{
  Heap *heap;

  heap = BLD_heap_new();
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  EXPECT_EQ(BLD_heap_len(heap), 0);
  BLD_heap_free(heap, nullptr);
}

TEST(heap, One)
{
  Heap *heap;
  const char *in = "test";

  heap = BLD_heap_new();

  BLD_heap_insert(heap, 0.0f, const_cast<char *>(in));
  EXPECT_FALSE(BLD_heap_is_empty(heap));
  EXPECT_EQ(BLD_heap_len(heap), 1);
  EXPECT_EQ(in, BLD_heap_pop_min(heap));
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  EXPECT_EQ(BLD_heap_len(heap), 0);
  BLD_heap_free(heap, nullptr);
}

TEST(heap, Range)
{
  const int items_total = SIZE;
  Heap *heap = BLD_heap_new();
  for (int in = 0; in < items_total; in++) {
    BLD_heap_insert(heap, float(in), POINTER_FROM_INT(in));
  }
  for (int out_test = 0; out_test < items_total; out_test++) {
    EXPECT_EQ(out_test, POINTER_AS_INT(BLD_heap_pop_min(heap)));
  }
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  BLD_heap_free(heap, nullptr);
}

TEST(heap, RangeReverse)
{
  const int items_total = SIZE;
  Heap *heap = BLD_heap_new();
  for (int in = 0; in < items_total; in++) {
    BLD_heap_insert(heap, float(-in), POINTER_FROM_INT(-in));
  }
  for (int out_test = items_total - 1; out_test >= 0; out_test--) {
    EXPECT_EQ(-out_test, POINTER_AS_INT(BLD_heap_pop_min(heap)));
  }
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  BLD_heap_free(heap, nullptr);
}

TEST(heap, RangeRemove)
{
  const int items_total = SIZE;
  Heap *heap = BLD_heap_new();
  HeapNode **nodes = MEM_new_array_uninitialized<HeapNode *>(size_t(items_total), __func__);
  for (int in = 0; in < items_total; in++) {
    nodes[in] = BLD_heap_insert(heap, float(in), POINTER_FROM_INT(in));
  }
  for (int i = 0; i < items_total; i += 2) {
    BLD_heap_remove(heap, nodes[i]);
    nodes[i] = nullptr;
  }
  for (int out_test = 1; out_test < items_total; out_test += 2) {
    EXPECT_EQ(out_test, POINTER_AS_INT(BLD_heap_pop_min(heap)));
  }
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  BLD_heap_free(heap, nullptr);
  MEM_delete(nodes);
}

TEST(heap, Duplicates)
{
  const int items_total = SIZE;
  Heap *heap = BLD_heap_new();
  for (int in = 0; in < items_total; in++) {
    BLD_heap_insert(heap, 1.0f, nullptr);
  }
  for (int out_test = 0; out_test < items_total; out_test++) {
    EXPECT_EQ(0, POINTER_AS_INT(BLD_heap_pop_min(heap)));
  }
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  BLD_heap_free(heap, nullptr);
}

static void random_heap_helper(const int items_total, const int random_seed)
{
  Heap *heap = BLD_heap_new();
  float *values = MEM_new_array_uninitialized<float>(size_t(items_total), __func__);
  range_fl(values, items_total);
  BLD_array_randomize(values, sizeof(float), items_total, random_seed);
  for (int i = 0; i < items_total; i++) {
    BLD_heap_insert(heap, values[i], POINTER_FROM_INT(int(values[i])));
  }
  for (int out_test = 0; out_test < items_total; out_test++) {
    EXPECT_EQ(out_test, POINTER_AS_INT(BLD_heap_pop_min(heap)));
  }
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  BLD_heap_free(heap, nullptr);
  MEM_delete(values);
}

TEST(heap, Rand1)
{
  random_heap_helper(1, 1234);
}
TEST(heap, Rand2)
{
  random_heap_helper(2, 1234);
}
TEST(heap, Rand100)
{
  random_heap_helper(100, 4321);
}

TEST(heap, ReInsertSimple)
{
  const int items_total = SIZE;
  Heap *heap = BLD_heap_new();
  HeapNode **nodes = MEM_new_array_uninitialized<HeapNode *>(size_t(items_total), __func__);
  for (int in = 0; in < items_total; in++) {
    nodes[in] = BLD_heap_insert(heap, float(in), POINTER_FROM_INT(in));
  }
  for (int i = 0; i < items_total; i++) {
    BLD_heap_node_value_update(heap, nodes[i], float(items_total + i));
  }

  for (int out_test = 0; out_test < items_total; out_test++) {
    EXPECT_EQ(out_test, POINTER_AS_INT(BLD_heap_pop_min(heap)));
  }

  EXPECT_TRUE(BLD_heap_is_empty(heap));
  BLD_heap_free(heap, nullptr);
  MEM_delete(nodes);
}

static void random_heap_reinsert_helper(const int items_total, const int random_seed)
{
  Heap *heap = BLD_heap_new();
  HeapNode **nodes = MEM_new_array_uninitialized<HeapNode *>(size_t(items_total), __func__);
  for (int in = 0; in < items_total; in++) {
    nodes[in] = BLD_heap_insert(heap, float(in), POINTER_FROM_INT(in));
  }
  BLD_array_randomize(nodes, sizeof(HeapNode *), items_total, random_seed);
  for (int i = 0; i < items_total; i++) {
    BLD_heap_node_value_update(heap, nodes[i], float(i));
  }
  EXPECT_TRUE(BLD_heap_is_valid(heap));

  for (int out_test = 0; out_test < items_total; out_test++) {
    HeapNode *node_top = BLD_heap_top(heap);
    float out = BLD_heap_node_value(node_top);
    EXPECT_EQ(out, BLD_heap_top_value(heap));
    EXPECT_EQ(float(out_test), out);
    BLD_heap_pop_min(heap);
  }
  EXPECT_TRUE(BLD_heap_is_empty(heap));
  BLD_heap_free(heap, nullptr);
  MEM_delete(nodes);
}

TEST(heap, ReInsertRandom1)
{
  random_heap_reinsert_helper(1, 1234);
}
TEST(heap, ReInsertRandom2)
{
  random_heap_reinsert_helper(2, 1234);
}
TEST(heap, ReInsertRandom100)
{
  random_heap_reinsert_helper(100, 4321);
}
TEST(heap, ReInsertRandom1024)
{
  random_heap_reinsert_helper(1024, 9876);
}
TEST(heap, ReInsertRandom2048)
{
  random_heap_reinsert_helper(2048, 5321);
}

}  // namespace blinder
