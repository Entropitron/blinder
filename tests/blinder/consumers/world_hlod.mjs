// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const bytes = await readFile(process.argv[2]);
const expect = JSON.parse(await readFile(process.argv[3], 'utf8'));
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
const {scene} = await new GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const meshes = [];
scene.traverse(obj => { if (obj.isMesh) meshes.push(obj); });
assert.equal(meshes.length, expect.draws);
const samples = [];
for (const mesh of meshes) {
  const position = mesh.geometry.attributes.position;
  const color = mesh.geometry.attributes.color;
  const tint = mesh.material.color;
  for (let i = 0; i < position.count; i += 1) {
    const rgb = color ? [color.getX(i), color.getY(i), color.getZ(i)] : [tint.r, tint.g, tint.b];
    samples.push({position: [position.getX(i), position.getY(i), position.getZ(i)], color: rgb});
  }
}
for (const wanted of expect.samples) {
  const found = samples.find(sample => sample.position.every((value, axis) => Math.abs(value - wanted.position[axis]) < 1e-4));
  assert.ok(found, JSON.stringify(wanted.position));
  assert.ok(found.color.every((value, axis) => Math.abs(value - wanted.color[axis]) < 1e-4), JSON.stringify(found.color));
}
console.log(`Three.js: ${meshes.length} draws, ${samples.length} vertices, validator clean`);
