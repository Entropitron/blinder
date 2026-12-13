// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
import {createRequire, Module} from 'node:module';
import {dirname, join} from 'node:path';
import {runInThisContext} from 'node:vm';

// Three's package is ESM, so the bundled CJS decoder has to be evaluated as a script.
const require = createRequire(import.meta.url);
const wrapper = require.resolve('three/examples/jsm/libs/draco/gltf/draco_wasm_wrapper.js');
const decoderModule = {exports: {}};
runInThisContext(Module.wrap(await readFile(wrapper, 'utf8')))(
  decoderModule.exports, require, decoderModule, wrapper, dirname(wrapper));
const wasm = await readFile(join(dirname(wrapper), 'draco_decoder.wasm'));
const draco = await decoderModule.exports({wasmBinary: wasm});

const root = process.argv[2];
const bytes = await readFile(join(root, 'native.glb'));
const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
assert.equal(bytes.toString('latin1', 0, 4), 'glTF');
const jsonLength = view.getUint32(12, true);
const json = JSON.parse(bytes.toString('utf8', 20, 20 + jsonLength));
const binStart = 28 + jsonLength;
const binLength = view.getUint32(20 + jsonLength, true);
const bin = bytes.subarray(binStart, binStart + binLength);

const prim = json.meshes[0].primitives[0];
assert.equal(prim.mode, 4);
const ext = prim.extensions.KHR_draco_mesh_compression;
const ids = ext.attributes;
assert.ok(['POSITION', 'NORMAL', 'TEXCOORD_0'].every((name) => Number.isInteger(ids[name])));
const spec = json.bufferViews[ext.bufferView];
const compressed = bin.subarray(spec.byteOffset ?? 0, (spec.byteOffset ?? 0) + spec.byteLength);

const decoder = new draco.Decoder();
assert.equal(decoder.GetEncodedGeometryType(compressed), draco.TRIANGULAR_MESH);
const mesh = new draco.Mesh();
const status = decoder.DecodeArrayToMesh(compressed, compressed.byteLength, mesh);
assert.ok(status.ok(), status.error_msg());

const vector = (values, n) => Array.from({length: values.length / n}, (_, i) =>
  Array.from(values.subarray(n * i, n * i + n)));

function floats(uniqueId, components) {
  const attribute = decoder.GetAttributeByUniqueId(mesh, uniqueId);
  assert.equal(attribute.num_components(), components);
  const count = mesh.num_points();
  const byteLength = count * components * 4;
  const ptr = draco._malloc(byteLength);
  try {
    assert.ok(decoder.GetAttributeDataArrayForAllPoints(
      mesh, attribute, draco.DT_FLOAT32, byteLength, ptr));
    return vector(new Float32Array(draco.HEAPF32.buffer, ptr, byteLength / 4).slice(), components);
  } finally {
    draco._free(ptr);
  }
}

const faces = mesh.num_faces();
const indexBytes = faces * 12;
const indexPtr = draco._malloc(indexBytes);
let indices;
try {
  assert.ok(decoder.GetTrianglesUInt32Array(mesh, indexBytes, indexPtr));
  indices = vector(new Uint32Array(draco.HEAPF32.buffer, indexPtr, faces * 3).slice(), 1);
} finally {
  draco._free(indexPtr);
}

const positions = floats(ids.POSITION, 3);
const normals = floats(ids.NORMAL, 3);
const texcoords = floats(ids.TEXCOORD_0, 2);
assert.equal(positions.length, json.accessors[prim.attributes.POSITION].count);
assert.equal(normals.length, positions.length);
assert.equal(texcoords.length, positions.length);
assert.equal(indices.length, json.accessors[prim.indices].count);
assert.ok(indices.length > 3 && indices.length % 3 === 0);
for (const [index] of indices) assert.ok(index >= 0 && index < positions.length);
for (const position of positions) {
  assert.ok(Math.abs(Math.hypot(...position) - 1) < .002);
}

await writeFile(join(root, 'expected.json'), JSON.stringify({positions, normals, texcoords, indices}));
