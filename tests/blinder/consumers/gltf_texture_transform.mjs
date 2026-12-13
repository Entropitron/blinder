// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {basename, dirname, join} from 'node:path';
import {LoadingManager} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

globalThis.self = globalThis;
globalThis.ProgressEvent ??= class extends Event {};
// Node has no ImageBitmap. The UV matrix does not depend on decoded pixels.
globalThis.createImageBitmap = async blob => {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  assert.equal(String.fromCharCode(...bytes.subarray(1, 4)), 'PNG');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {width: view.getUint32(16), height: view.getUint32(20), close() {}};
};

// glTF T * R * S, matching the KHR_texture_transform GLSL matrix:
// u' = sx cos u + sy sin v + ox
// v' = -sx sin u + sy cos v + oy
function spec(uv, offset, rotation, scale) {
  const c = Math.cos(rotation);
  const s = Math.sin(rotation);
  const [u, v] = uv;
  const [sx, sy] = scale;
  const [ox, oy] = offset;
  return [sx * c * u + sy * s * v + ox, -sx * s * u + sy * c * v + oy];
}

function apply(matrix, uv) {
  const e = matrix.elements;
  const [u, v] = uv;
  return [e[0] * u + e[3] * v + e[6], e[1] * u + e[4] * v + e[7]];
}

function near(actual, expected, label) {
  assert.ok(Math.abs(actual[0] - expected[0]) < 1e-6 && Math.abs(actual[1] - expected[1]) < 1e-6,
    `${label}: ${actual} != ${expected}`);
}

const samples = [[0, 0], [0.2, 0.8], [1, 0]];
const base = {offset: [0.25, -0.5], rotation: Math.PI / 5, scale: [-1.5, 0.5]};
const metal = {offset: [0, 0], rotation: 0, scale: [1, -1]};
const emissive = {offset: [0.125, 0.375], rotation: 0, scale: [-2, 3]};

for (const file of process.argv.slice(2)) {
  const bytes = await readFile(file);
  const dir = dirname(file);
  const {issues} = await validateBytes(bytes, {
    uri: basename(file),
    externalResourceFunction: uri => readFile(join(dir, decodeURIComponent(uri))),
  });
  assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
  assert.equal(issues.truncated, false);
  assert.deepEqual(issues.messages.filter(item => item.code === 'UNSUPPORTED_EXTENSION'), []);
  const manager = new LoadingManager();
  if (file.endsWith('.gltf')) {
    const resources = new Map();
    for (const buffer of JSON.parse(bytes).buffers) {
      if (!buffer.uri || buffer.uri.startsWith('data:')) continue;
      const bin = await readFile(join(dir, decodeURIComponent(buffer.uri)));
      resources.set(buffer.uri, `data:application/octet-stream;base64,${bin.toString('base64')}`);
    }
    manager.setURLModifier(uri => resources.has(uri) ? resources.get(uri) : uri);
  }
  const {scene} = await new GLTFLoader(manager).parseAsync(
    bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
  const mesh = scene.getObjectByName('Painted');
  const material = mesh.material;
  assert.equal(material.map.channel, 1);
  assert.equal(material.map.matrixAutoUpdate, false);
  assert.equal(material.emissiveMap.matrixAutoUpdate, true);
  assert.equal(material.normalScale.x, 2);
  assert.equal(material.aoMapIntensity, 0.25);
  const probes = [
    ['base', material.map, base],
    ['metal', material.metalnessMap, metal],
    ['roughness', material.roughnessMap, metal],
    ['emissive', material.emissiveMap, emissive],
    ['normal', material.normalMap, {offset: [0, 0], rotation: -0.3, scale: [1, 1]}],
    ['occlusion', material.aoMap, {offset: [0.1, 0.2], rotation: 0, scale: [2, -0.25]}],
  ];
  for (const [name, texture, transform] of probes) {
    if (texture.matrixAutoUpdate) texture.updateMatrix();
    for (const uv of samples) {
      const actual = apply(texture.matrix, uv);
      near(actual, spec(uv, transform.offset, transform.rotation, transform.scale), `${name} ${uv}`);
    }
  }
  console.log(`${basename(file)}: validator 0 errors; Three.js ${probes.length * samples.length} UV checks`);
}
