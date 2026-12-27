# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

if(HAVE_EXECINFO_H)
  add_definitions(-DHAVE_EXECINFO_H)
endif()

set(INC
  PUBLIC .
  ../../../intern/eigen
)

set(INC_SYS
)

set(SRC
  intern/BLD_assert.cc
  intern/BLD_color.cc
  intern/BLD_colorspace.cc
  intern/BLD_dial_2d.cc
  intern/BLD_dynstr.cc
  intern/BLD_filelist.cc
  intern/BLD_ghash.cc
  intern/BLD_ghash_utils.cc
  intern/BLD_heap.cc
  intern/BLD_heap_simple.cc
  intern/BLD_kdopbvh.cc
  intern/BLD_linklist.cc
  intern/BLD_linklist_lockfree.cc
  intern/BLD_memarena.cc
  intern/BLD_memblock.cc
  intern/BLD_mempool.cc
  intern/BLD_mmap.cc
  intern/BLD_subprocess.cc
  intern/BLD_timer.cc
  intern/array_store.cc
  intern/array_store_rle.cc
  intern/array_store_utils.cc
  intern/array_utils.cc
  intern/array_utils_c.cc
  intern/astar.cc
  intern/atomic_disjoint_set.cc
  intern/bit_bool_conversion.cc
  intern/bit_ref.cc
  intern/bit_span.cc
  intern/bitmap.cc
  intern/bitmap_draw_2d.cc
  intern/boxpack_2d.cc
  intern/cache_mutex.cc
  intern/compression.cc
  intern/compute_context.cc
  intern/convexhull_2d.cc
  intern/cpp_type.cc
  intern/cpp_types.cc
  intern/csv_parse.cc
  intern/delaunay_2d.cc
  intern/dot_export.cc
  intern/easing.cc
  intern/endian_switch.cc
  intern/expr_pylike_eval.cc
  intern/fftw.cc
  intern/fileops.cc
  intern/fileops_c.cc
  intern/filereader_file.cc
  intern/filereader_gzip.cc
  intern/filereader_memory.cc
  intern/filereader_zstd.cc
  intern/fnmatch.cc
  intern/generic_vector_array.cc
  intern/generic_virtual_array.cc
  intern/generic_virtual_vector_array.cc
  intern/gsqueue.cc
  intern/hash_md5.cc
  intern/hash_mm2a.cc
  intern/hash_mm3.cc
  intern/hash_tables.cc
  intern/implicit_sharing.cc
  intern/index_mask.cc
  intern/index_mask_expression.cc
  intern/index_range.cc
  intern/jitter_2d.cc
  intern/kdtree.cc
  intern/lasso_2d.cc
  intern/lazy_threading.cc
  intern/length_parameterize.cc
  intern/listbase.cc
  intern/math_base.cc
  intern/math_base_inline.cc
  intern/math_base_safe_inline.cc
  intern/math_basis_types.cc
  intern/math_bits_inline.cc
  intern/math_boolean.cc
  intern/math_color.cc
  intern/math_color_blend_inline.cc
  intern/math_color_inline.cc
  intern/math_filter.cc
  intern/math_geom.cc
  intern/math_geom_inline.cc
  intern/math_half.cc
  intern/math_interp.cc
  intern/math_matrix.cc
  intern/math_matrix_c.cc
  intern/math_rotation.cc
  intern/math_rotation_c.cc
  intern/math_solvers.cc
  intern/math_statistics.cc
  intern/math_time.cc
  intern/math_vec.cc
  intern/math_vector.cc
  intern/math_vector_inline.cc
  intern/memory_cache.cc
  intern/memory_cache_file_load.cc
  intern/memory_counter.cc
  intern/mesh_boolean.cc
  intern/mesh_intersect.cc
  intern/noise.cc
  intern/noise_c.cc
  intern/offset_indices.cc
  intern/ordered_edge.cc
  intern/path_utils.cc
  intern/polyfill_2d.cc
  intern/polyfill_2d_beautify.cc
  intern/quadric.cc
  intern/radial_tiling_wrapper.cc
  intern/rand.cc
  intern/rct.cc
  intern/resource_scope.cc
  intern/scanfill.cc
  intern/scanfill_utils.cc
  intern/serialize.cc
  intern/session_uid.cc
  intern/smaa_textures.cc
  intern/sort.cc
  intern/sort_utils.cc
  intern/stack.cc
  intern/storage.cc
  intern/string.cc
  intern/string_cursor_utf8.cc
  intern/string_ref.cc
  intern/string_search.cc
  intern/string_utf8.cc
  intern/string_utils.cc
  intern/system.cc
  intern/task_graph.cc
  intern/task_iterator.cc
  intern/task_pool.cc
  intern/task_range.cc
  intern/task_scheduler.cc
  intern/tempfile.cc
  intern/threads.cc
  intern/time.cc
  intern/timecode.cc
  intern/timeit.cc
  intern/ustring.cc
  intern/uuid.cc
  intern/vector.cc
  intern/virtual_array.cc
  intern/voxel.cc
  # Private headers.
  intern/BLD_mempool_private.h

  # Header as source (included in C files above).
  intern/list_sort_impl.h
  intern/radial_tiling_shared.hh

  BLD_alloca.hh
  BLD_allocator.hh
  BLD_any.hh
  BLD_any_derived.hh
  BLD_array.hh
  BLD_array_state.hh
  BLD_array_store.hh
  BLD_array_store_utils.hh
  BLI_array_utils.hh
  BLD_array_utils_c.hh
  BLD_asan.hh
  BLD_assert.hh
  BLD_astar.hh
  BLD_atomic_disjoint_set.hh
  BLD_binary_search.hh
  BLD_bit_bool_conversion.hh
  BLD_bit_group_vector.hh
  BLD_bit_ref.hh
  BLD_bit_span.hh
  BLD_bit_span_ops.hh
  BLD_bit_span_to_index_ranges.hh
  BLD_bit_vector.hh
  BLD_bitmap.hh
  BLD_bitmap_draw_2d.hh
  BLD_bounds.hh
  BLD_bounds_types.hh
  BLD_boxpack_2d.hh
  BLD_build_config.hh
  BLD_cache_mutex.hh
  BLD_color.hh
  BLD_color_mix.hh
  BLD_color_types.hh
  BLD_colorspace.hh
  BLD_compiler_attrs.hh
  BLD_compiler_compat.hh
  BLD_compiler_typecheck.hh
  BLD_compression.hh
  BLD_compute_context.hh
  BLD_concurrent_map.hh
  BLD_concurrent_set.hh
  BLD_console.hh
  BLD_convexhull_2d.hh
  BLD_cpp_type.hh
  BLD_cpp_type_make.hh
  BLD_csv_parse.hh
  BLD_delaunay_2d.hh
  BLD_devirtualize_parameters.hh
  BLD_dial_2d.hh
  BLD_disjoint_set.hh
  BLD_dot_export.hh
  BLD_dot_export_attribute_enums.hh
  BLD_dot_export_fwd.hh
  BLD_dynamic_stack_buffer.hh
  BLD_dynstr.hh
  BLD_easing.hh
  BLD_endian_defines.hh
  BLD_endian_switch.hh
  BLD_endian_switch_inline.hh
  BLD_enum_flags.hh
  BLD_enumerable_thread_specific.hh
  BLD_execution_mode.hh
  BLD_expr_pylike_eval.hh
  BLD_fftw.hh
  BLD_fileops.hh
  BLD_fileops_types.hh
  BLD_filereader.hh
  BLD_fixed_string.hh
  BLD_fixed_width_int.hh
  BLD_fixed_width_int_str.hh
  BLD_fnmatch.hh
  BLD_function_ref.hh
  BLD_generic_array.hh
  BLD_generic_key.hh
  BLD_generic_key_string.hh
  BLD_generic_pointer.hh
  BLD_generic_span.hh
  BLD_generic_value_map.hh
  BLD_generic_vector_array.hh
  BLD_generic_virtual_array.hh
  BLD_generic_virtual_vector_array.hh
  BLD_ghash.hh
  BLD_gsqueue.hh
  BLD_hash.hh
  BLD_hash_c.hh
  BLD_hash_fwd.hh
  BLD_hash_md5.hh
  BLD_hash_mm2a.hh
  BLD_hash_mm3.hh
  BLD_hash_tables.hh
  BLD_heap.hh
  BLD_heap_simple.hh
  BLD_implicit_sharing.hh
  BLD_implicit_sharing_ptr.hh
  BLD_index_mask.hh
  BLD_index_mask_expression.hh
  BLD_index_mask_fwd.hh
  BLD_index_range.hh
  BLD_index_ranges_builder.hh
  BLD_index_ranges_builder_fwd.hh
  BLD_inplace_priority_queue.hh
  BLD_iterator.hh
  BLD_jitter_2d.hh
  BLD_kdopbvh.hh
  BLD_kdtree.hh
  BLD_kdtree_new.hh
  BLD_kdtree_types.hh
  BLD_lasso_2d.hh
  BLD_lazy_threading.hh
  BLD_length_parameterize.hh
  BLD_linear_allocator.hh
  BLD_linear_allocator_chunked_list.hh
  BLD_link_utils.hh
  BLD_linklist.hh
  BLD_linklist_lockfree.hh
  BLD_linklist_stack.hh
  BLD_listbase.hh
  BLD_listbase_iterator.hh
  BLD_listbase_wrapper.hh
  BLD_map.hh
  BLD_map_slots.hh
  BLD_math_angle_types.hh
  BLD_math_axis_angle.hh
  BLD_math_axis_angle_types.hh
  BLD_math_base.hh
  BLD_math_base_c.hh
  BLD_math_base_safe.hh
  BLD_math_basis_types.hh
  BLD_math_bits.hh
  BLD_math_boolean.hh
  BLD_math_color.hh
  BLD_math_color_blend.hh
  BLD_math_color_c.hh
  BLD_math_constants.hh
  BLD_math_euler.hh
  BLD_math_euler_types.hh
  BLD_math_filter.hh
  BLD_math_geom.hh
  BLD_math_geom_c.hh
  BLD_math_half.hh
  BLD_math_inline.hh
  BLD_math_interp.hh
  BLD_math_matrix.hh
  BLD_math_matrix_c.hh
  BLD_math_matrix_types.hh
  BLD_math_mpq.hh
  BLD_math_quaternion.hh
  BLD_math_quaternion_types.hh
  BLD_math_rotation.hh
  BLD_math_rotation_c.hh
  BLD_math_rotation_legacy.hh
  BLD_math_rotation_types.hh
  BLD_math_solvers.hh
  BLD_math_statistics.hh
  BLD_math_time.hh
  BLD_math_vector.hh
  BLD_math_vector_c.hh
  BLD_math_vector_mpq_types.hh
  BLD_math_vector_swizzle.hh
  BLD_math_vector_types.hh
  BLD_math_vector_unroll.hh
  BLD_memarena.hh
  BLD_memblock.hh
  BLD_memory_cache.hh
  BLD_memory_cache_file_load.hh
  BLD_memory_counter.hh
  BLD_memory_counter_fwd.hh
  BLD_memory_utils.hh
  BLD_mempool.hh
  BLD_mesh_boolean.hh
  BLD_mesh_intersect.hh
  BLD_mmap.hh
  BLD_multi_value_map.hh
  BLD_mutex.hh
  BLD_noise.hh
  BLD_noise_c.hh
  BLD_normalized_int_types.hh
  BLD_offset_indices.hh
  BLD_offset_span.hh
  BLD_ordered_edge.hh
  BLD_parameter_pack_utils.hh
  BLD_path_utils.hh
  BLD_polyfill_2d.hh
  BLD_polyfill_2d_beautify.hh
  BLD_pool.hh
  BLD_probing_strategies.hh
  BLD_quadric.hh
  BLD_radial_tiling.hh
  BLD_rand.hh
  BLD_rand_c.hh
  BLD_random_access_iterator_mixin.hh
  BLD_rect.hh
  BLD_resource_scope.hh
  BLD_scanfill.hh
  BLD_serialize.hh
  BLD_session_uid.hh
  BLD_set.hh
  BLD_set_slots.hh
  BLD_shared_cache.hh
  BLD_simd.hh
  BLD_smaa_textures.hh
  BLD_sort.hh
  BLD_sort_utils.hh
  BLD_span.hh
  BLD_stack.hh
  BLD_stack_c.hh
  BLD_strict_flags.hh
  BLD_string.hh
  BLD_string_cursor_utf8.hh
  BLD_string_ref.hh
  BLD_string_search.hh
  BLD_string_utf8.hh
  BLD_string_utf8_symbols.hh
  BLD_string_utils.hh
  BLD_sub_frame.hh
  BLD_subprocess.hh
  BLD_sys_types.hh
  BLD_system.hh
  BLD_task.hh
  BLD_task_c.hh
  BLD_task_size_hints.hh
  BLD_tempfile.hh
  BLD_threads.hh
  BLD_time.hh
  BLD_time_utildefines.hh
  BLD_timecode.hh
  BLD_timeit.hh
  BLD_timer.hh
  BLD_unique_hash.hh
  BLD_unique_sorted_indices.hh
  BLD_unroll.hh
  BLD_ustring.hh
  BLD_utildefines.hh
  BLD_utildefines_iter.hh
  BLD_utildefines_stack.hh
  BLD_utildefines_variadic.hh
  BLD_utility_mixins.hh
  BLD_uuid.hh
  BLD_vector.hh
  BLD_vector_list.hh
  BLD_vector_set.hh
  BLD_vector_set_slots.hh
  BLD_virtual_array.hh
  BLD_virtual_array_fwd.hh
  BLD_virtual_array_range_spans.hh
  BLD_virtual_vector_array.hh
  BLD_voxel.hh

  # Without these files listed, they aren't known to CMake.
  ../../../extern/json/include/json.hpp
)

set(LIB
  PUBLIC bf::dna
  PRIVATE bf::extern::json
  PRIVATE bf::extern::xxhash
  bf_intern_eigen
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::intern::clog
  PRIVATE bf::extern::wcwidth
  PRIVATE bf::intern::atomic
  PUBLIC bf::intern::profile
  PUBLIC bf::dependencies::fmt
  PRIVATE bf::dependencies::eigen
  PUBLIC bf::dependencies::optional::tbb
  PRIVATE bf::dependencies::zlib
  PRIVATE bf::dependencies::zstd
  PRIVATE bf::dependencies::optional::gmp
  PRIVATE bf::dependencies::optional::fftw3
  PUBLIC bf::dependencies::openimageio
)

if(NOT WITH_PYTHON_MODULE)
  list(APPEND SRC
    intern/BLD_args.cc

    BLD_args.hh
  )
endif()

if(WITH_MEM_VALGRIND)
  add_definitions(-DWITH_MEM_VALGRIND)
endif()

if(APPLE)
  list(APPEND SRC
    intern/fileops_apple.mm
    intern/storage_apple.mm
  )
endif()

if(UNIX AND NOT APPLE)
  list(APPEND LIB
    bf_intern_libc_compat
  )
endif()

# needed for BLD_subprocess.cc when using the mold linker.
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  list(APPEND LIB rt)
endif()

# no need to compile object files for inline headers.
set_source_files_properties(
  intern/math_base_inline.cc
  intern/math_base_safe_inline.cc
  intern/math_bits_inline.cc
  intern/math_color_blend_inline.cc
  intern/math_color_inline.cc
  intern/math_geom_inline.cc
  intern/math_vector_inline.cc
  PROPERTIES HEADER_FILE_ONLY TRUE
)

blender_add_lib(bf_blenlib "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
add_library(bf::blenlib ALIAS bf_blenlib)
