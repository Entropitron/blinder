/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 */

#include <cstdlib> /* abort() */
#include <cstring>

#include "BLD_utildefines.hh"
#include "MEM_guardedalloc.h"

#include "BLD_stack_c.hh" /* own include */

#include "BLD_strict_flags.hh" /* IWYU pragma: keep. Keep last. */

namespace blinder {

#define USE_TOTELEM

#define CHUNK_EMPTY size_t(-1)
/* target chunks size: 64kb */
#define CHUNK_SIZE_DEFAULT (1 << 16)
/* ensure we get at least this many elems per chunk */
#define CHUNK_ELEM_MIN 32

struct StackChunk {
  StackChunk *next;
  char data[0];
};

struct BLD_Stack {
  StackChunk *chunk_curr; /* currently active chunk */
  StackChunk *chunk_free; /* free chunks */
  size_t chunk_index;     /* index into 'chunk_curr' */
  size_t chunk_elem_max;  /* number of elements per chunk */
  size_t elem_size;
#ifdef USE_TOTELEM
  size_t elem_num;
#endif
};

static void *stack_get_last_elem(BLD_Stack *stack)
{
  return (static_cast<char *>((stack)->chunk_curr->data)) +
         ((stack)->elem_size * (stack)->chunk_index);
}

/**
 * \return number of elements per chunk, optimized for slop-space.
 */
static size_t stack_chunk_elem_max_calc(const size_t elem_size, size_t chunk_size)
{
  /* get at least this number of elems per chunk */
  const size_t elem_size_min = elem_size * CHUNK_ELEM_MIN;

  BLD_assert((elem_size != 0) && (chunk_size != 0));

  while (chunk_size <= elem_size_min) [[unlikely]] {
    chunk_size <<= 1;
  }

  /* account for slop-space */
  chunk_size -= (sizeof(StackChunk) + MEM_SIZE_OVERHEAD);

  return chunk_size / elem_size;
}

BLD_Stack *BLD_stack_new_ex(const size_t elem_size,
                            const char *description,
                            const size_t chunk_size)
{
  BLD_Stack *stack = MEM_new_zeroed<BLD_Stack>(description);

  stack->chunk_elem_max = stack_chunk_elem_max_calc(elem_size, chunk_size);
  stack->elem_size = elem_size;
  /* force init */
  stack->chunk_index = stack->chunk_elem_max - 1;

  return stack;
}

BLD_Stack *BLD_stack_new(const size_t elem_size, const char *description)
{
  return BLD_stack_new_ex(elem_size, description, CHUNK_SIZE_DEFAULT);
}

static void stack_free_chunks(StackChunk *data)
{
  while (data) {
    StackChunk *data_next = data->next;
    MEM_delete(data);
    data = data_next;
  }
}

void BLD_stack_free(BLD_Stack *stack)
{
  stack_free_chunks(stack->chunk_curr);
  stack_free_chunks(stack->chunk_free);
  MEM_delete(stack);
}

void *BLD_stack_push_r(BLD_Stack *stack)
{
  stack->chunk_index++;

  if (stack->chunk_index == stack->chunk_elem_max) [[unlikely]] {
    StackChunk *chunk;
    if (stack->chunk_free) {
      chunk = stack->chunk_free;
      stack->chunk_free = chunk->next;
    }
    else {
      chunk = static_cast<StackChunk *>(MEM_new_uninitialized(
          sizeof(*chunk) + (stack->elem_size * stack->chunk_elem_max), __func__));
    }
    chunk->next = stack->chunk_curr;
    stack->chunk_curr = chunk;
    stack->chunk_index = 0;
  }

  BLD_assert(stack->chunk_index < stack->chunk_elem_max);

#ifdef USE_TOTELEM
  stack->elem_num++;
#endif

  /* Return end of stack */
  return stack_get_last_elem(stack);
}

void BLD_stack_push(BLD_Stack *stack, const void *src)
{
  void *dst = BLD_stack_push_r(stack);
  memcpy(dst, src, stack->elem_size);
}

void BLD_stack_pop(BLD_Stack *stack, void *dst)
{
  BLD_assert(BLD_stack_is_empty(stack) == false);

  memcpy(dst, stack_get_last_elem(stack), stack->elem_size);

  BLD_stack_discard(stack);
}

void BLD_stack_pop_n(BLD_Stack *stack, void *dst, uint n)
{
  BLD_assert(n <= BLD_stack_count(stack));

  while (n--) {
    BLD_stack_pop(stack, dst);
    dst = static_cast<void *>(static_cast<char *>(dst) + stack->elem_size);
  }
}

void BLD_stack_pop_n_reverse(BLD_Stack *stack, void *dst, uint n)
{
  BLD_assert(n <= BLD_stack_count(stack));

  dst = static_cast<void *>(static_cast<char *>(dst) + (stack->elem_size * n));

  while (n--) {
    dst = static_cast<void *>(static_cast<char *>(dst) - stack->elem_size);
    BLD_stack_pop(stack, dst);
  }
}

void *BLD_stack_peek(BLD_Stack *stack)
{
  BLD_assert(BLD_stack_is_empty(stack) == false);

  return stack_get_last_elem(stack);
}

void BLD_stack_discard(BLD_Stack *stack)
{
  BLD_assert(BLD_stack_is_empty(stack) == false);

#ifdef USE_TOTELEM
  stack->elem_num--;
#endif
  if (--stack->chunk_index == CHUNK_EMPTY) [[unlikely]] {
    StackChunk *chunk_free;

    chunk_free = stack->chunk_curr;
    stack->chunk_curr = stack->chunk_curr->next;

    chunk_free->next = stack->chunk_free;
    stack->chunk_free = chunk_free;

    stack->chunk_index = stack->chunk_elem_max - 1;
  }
}

void BLD_stack_clear(BLD_Stack *stack)
{
#ifdef USE_TOTELEM
  if (stack->elem_num == 0) [[unlikely]] {
    return;
  }
  stack->elem_num = 0;
#else
  if (stack->chunk_curr == nullptr) [[unlikely]] {
    return;
  }
#endif

  stack->chunk_index = stack->chunk_elem_max - 1;

  if (stack->chunk_free) {
    if (stack->chunk_curr) {
      /* move all used chunks into tail of free list */
      StackChunk *chunk_free_last = stack->chunk_free;
      while (chunk_free_last->next) {
        chunk_free_last = chunk_free_last->next;
      }
      chunk_free_last->next = stack->chunk_curr;
      stack->chunk_curr = nullptr;
    }
  }
  else {
    stack->chunk_free = stack->chunk_curr;
    stack->chunk_curr = nullptr;
  }
}

size_t BLD_stack_count(const BLD_Stack *stack)
{
#ifdef USE_TOTELEM
  return stack->elem_num;
#else
  StackChunk *data = stack->chunk_curr;
  size_t elem_num = stack->chunk_index + 1;
  size_t i;
  if (elem_num != stack->chunk_elem_max) {
    data = data->next;
  }
  else {
    elem_num = 0;
  }
  for (i = 0; data; data = data->next) {
    i++;
  }
  elem_num += stack->chunk_elem_max * i;
  return elem_num;
#endif
}

bool BLD_stack_is_empty(const BLD_Stack *stack)
{
#ifdef USE_TOTELEM
  BLD_assert((stack->chunk_curr == nullptr) == (stack->elem_num == 0));
#endif
  return (stack->chunk_curr == nullptr);
}

}  // namespace blinder
