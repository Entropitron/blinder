// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {MeshoptEncoder as enc, MeshoptDecoder as dec} from 'meshoptimizer';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';

await Promise.all([enc.ready, dec.ready]);
const root = process.argv[2];
const bytes = await readFile(join(root, 'native.glb'));
const {scene} = await new GLTFLoader().setMeshoptDecoder(dec).parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const {geometry} = scene.getObjectByName('Ball');
const {position} = geometry.attributes;
assert.ok(position.count > 100);
for (let i = 0; i < position.count; i++) {
  assert.ok(Math.abs(Math.hypot(position.getX(i), position.getY(i), position.getZ(i)) - 1) < .002);
}
const vector = (values, n) => Array.from({length: values.length / n}, (_, i) =>
  Array.from(values.slice(n*i, n*i+n)));
const result = {positions: vector(position.array, 3), indices: vector(geometry.index.array, 1)};
for (const version of [0, 1]) {
  const codec = version ? 'KHR_meshopt_compression' : 'EXT_meshopt_compression';
  const doc = {asset: {version: '2.0'}, extensionsUsed: [codec], extensionsRequired: [codec],
               bufferViews: [], accessors: []};
  const chunks = [];
  const expected = [];
  let size = 0;
  let logical = 0;
  function add(data, count, stride, mode, filter, type, componentType, ArrayType) {
    const compressed = enc.encodeGltfBuffer(data, count, stride, mode, version);
    const decoded = new Uint8Array(count * stride);
    dec.decodeGltfBuffer(decoded, count, stride, compressed, mode, filter);
    expected.push(vector(new ArrayType(decoded.buffer), stride / ArrayType.BYTES_PER_ELEMENT));
    const spec = {buffer: 0, byteOffset: size, byteLength: compressed.length, byteStride: stride, mode, filter, count};
    doc.accessors.push({bufferView: doc.bufferViews.length, count, type, componentType});
    doc.bufferViews.push({buffer: 1, byteOffset: logical, byteLength: decoded.length, extensions: {[codec]: spec}});
    logical += decoded.length;
    chunks.push(compressed);
    size += compressed.length;
  }
  const floats = new Float32Array([1, 0, 0, 1, 0, .6, .8, 1, 0, 0, 1, 1]);
  const quats = new Float32Array([0, 0, 0, 1, 0, .6, .8, 0, 0, 0, 1, 0]);
  add(new Uint8Array(floats.buffer), 3, 16, 'ATTRIBUTES', 'NONE', 'VEC4', 5126, Float32Array);
  add(enc.encodeFilterExp(floats, 3, 16, 12), 3, 16, 'ATTRIBUTES', 'EXPONENTIAL', 'VEC4', 5126, Float32Array);
  add(enc.encodeFilterOct(floats, 3, 4, 8), 3, 4, 'ATTRIBUTES', 'OCTAHEDRAL', 'VEC4', 5120, Int8Array);
  add(enc.encodeFilterQuat(quats, 3, 8, 12), 3, 8, 'ATTRIBUTES', 'QUATERNION', 'VEC4', 5122, Int16Array);
  if (version) add(enc.encodeFilterColor(floats, 3, 4, 8), 3, 4, 'ATTRIBUTES', 'COLOR', 'VEC4', 5121, Uint8Array);
  add(new Uint8Array(new Uint32Array([2, 1, 0, 1, 2, 0]).buffer), 6, 4, 'TRIANGLES', 'NONE', 'SCALAR', 5125, Uint32Array);
  add(new Uint8Array(new Uint16Array([1, 0, 2, 1]).buffer), 4, 2, 'INDICES', 'NONE', 'SCALAR', 5123, Uint16Array);
  doc.buffers = [{byteLength: size, uri: `data:application/octet-stream;base64,${Buffer.concat(chunks).toString('base64')}`},
                 {byteLength: logical, extensions: {[codec]: {fallback: true}}}];
  await writeFile(join(root, `${codec}.gltf`), JSON.stringify(doc));
  result[codec] = expected;
}
await writeFile(join(root, 'expected.json'), JSON.stringify(result));
