# SPDX-FileCopyrightText: 2026 The glTF-Blender-IO authors
#
# SPDX-License-Identifier: Apache-2.0

import ctypes
from .gltf2_io_gltf import ImportError
from ..com.library import dll_path


class MeshoptDecoder:
    """Meshopt decoder."""
    def __new__(cls, *args, **kwargs):
        raise RuntimeError("%s should not be instantiated" % cls)

    @staticmethod
    def find_library():
        """Find the Meshopt decoder library."""
        path = dll_path('bf_intern_meshopt_bridge', 'MeshOptimizer')
        if path is not None and path.exists() and path.is_file():
            return path
        else:
            raise ImportError("Meshopt decoder library not found at {}".format(path))

    @staticmethod
    def load_library(gltf):
        """Load the Meshopt decoder library."""
        if hasattr(gltf, 'meshopt_decoder'):
            return
        lib_path = MeshoptDecoder.find_library()
        try:
            lib = ctypes.CDLL(lib_path.resolve())
        except Exception as e:
            raise ImportError("Failed to load Meshopt decoder library: {}".format(e))

        gltf.meshopt_decoder = lib

        # Define type signatures for the decoder functions
        decode_funcs = [
            lib.decodeVertexBuffer,
            lib.decodeIndexBuffer,
            lib.decodeIndexSequence,
        ]
        for func in decode_funcs:
            func.restype = ctypes.c_int
            func.argtypes = [
                ctypes.c_void_p,  # void* destination
                ctypes.c_size_t,  # size_t count
                ctypes.c_size_t,  # size_t stride
                ctypes.POINTER(ctypes.c_ubyte),  # const unsigned char* buffer
                ctypes.c_size_t,  # size_t buffer_size
            ]

        filter_funcs = [
            lib.decodeFilterOct,
            lib.decodeFilterQuat,
            lib.decodeFilterExp,
        ]
        if hasattr(lib, 'decodeFilterColor'):
            filter_funcs.append(lib.decodeFilterColor)
        for func in filter_funcs:
            func.restype = None
            func.argtypes = [
                ctypes.c_void_p,  # void* buffer
                ctypes.c_size_t,  # size_t count
                ctypes.c_size_t,  # size_t stride
            ]

    @staticmethod
    def get_buffer_view(gltf, bufferview_index):
        """Decodes EXT/KHR_meshopt_compression buffer view."""
        # Check if already in cache
        if not hasattr(gltf, 'meshopt_cache'):
            gltf.meshopt_cache = {}
        if bufferview_index in gltf.meshopt_cache:
            return gltf.meshopt_cache[bufferview_index]

        bufview = gltf.data.buffer_views[bufferview_index]
        if 'EXT_meshopt_compression' in bufview.extensions:
            ext = bufview.extensions['EXT_meshopt_compression']
        else:
            ext = bufview.extensions['KHR_meshopt_compression']

        buffer_idx = ext['buffer']
        byte_length = ext['byteLength']
        byte_offset = ext.get('byteOffset', 0)

        # load buffer
        if buffer_idx not in gltf.buffers:
            gltf.load_buffer(buffer_idx)

        buffer = gltf.buffers[buffer_idx]
        buffer = buffer[byte_offset:byte_offset + byte_length]
        output = MeshoptDecoder.decode(gltf, ext, buffer, bufview.byte_length)
        gltf.meshopt_cache[bufferview_index] = output
        return output

    @staticmethod
    def decode(context, ext, buffer, length):
        """Decode one compressed range for either the scene importer or a document reader."""
        byte_stride = ext['byteStride']
        count = ext['count']
        mode = ext['mode']
        filter_name = ext.get('filter', 'NONE')
        if (type(count) is not int or count <= 0 or type(byte_stride) is not int
                or count * byte_stride != length or len(buffer) != ext['byteLength']):
            raise ImportError("Meshopt buffer length mismatch")
        if mode == 'ATTRIBUTES':
            if not (4 <= byte_stride <= 256 and byte_stride % 4 == 0):
                raise ImportError("Invalid meshopt attribute stride")
        elif mode in ('TRIANGLES', 'INDICES'):
            if byte_stride not in (2, 4) or filter_name != 'NONE' or (mode == 'TRIANGLES' and count % 3):
                raise ImportError("Invalid meshopt index layout")
        else:
            raise ImportError("Invalid meshopt mode")
        if ((filter_name == 'QUATERNION' and byte_stride != 8)
                or (filter_name in ('OCTAHEDRAL', 'COLOR') and byte_stride not in (4, 8))):
            raise ImportError("Invalid meshopt filter stride")
        MeshoptDecoder.load_library(context)
        lib = context.meshopt_decoder

        # Create output buffer
        output = memoryview(bytearray(count * byte_stride))
        dst_ptr = (ctypes.c_ubyte * len(output)).from_buffer(output)
        # TODO: this creates a copy of the buffer, we should be able to decode in place without copy
        buffer_ptr = (ctypes.c_ubyte * len(buffer)).from_buffer_copy(buffer)

        decode_func = {
            'ATTRIBUTES': lib.decodeVertexBuffer,
            'TRIANGLES': lib.decodeIndexBuffer,
            'INDICES': lib.decodeIndexSequence,
        }.get(mode)

        error_code = decode_func(
            dst_ptr,
            count,
            byte_stride,
            buffer_ptr,
            len(buffer),
        )
        if error_code != 0:
            raise ImportError("Meshopt decoding failed with error code {}".format(error_code))

        if filter_name != 'NONE':
            filter_func = {
                'OCTAHEDRAL': lib.decodeFilterOct,
                'QUATERNION': lib.decodeFilterQuat,
                'EXPONENTIAL': lib.decodeFilterExp,
                'COLOR': getattr(lib, 'decodeFilterColor', None),
            }.get(filter_name)
            if filter_func is None:
                raise ImportError("Unavailable meshopt filter: {}".format(filter_name))
            filter_func(dst_ptr, count, byte_stride)
        return output
