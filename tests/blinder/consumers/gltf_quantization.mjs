// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {Vector2, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {supportedExtensions, validateBytes, version} from 'gltf-validator';

const EXTENSION = 'KHR_mesh_quantization';
const bytes = new Uint8Array(await readFile(process.argv[2]));
const expected = JSON.parse(await readFile(process.argv[3], 'utf8'));
const {issues, info} = await validateBytes(bytes);
const messages = issues.messages ?? [];
assert.equal(issues.truncated, false);
assert.ok([...supportedExtensions()].includes(EXTENSION), `${version()} does not support ${EXTENSION}`);
assert.deepEqual(messages.filter(message =>
  message.code === 'UNSUPPORTED_EXTENSION' || message.code === 'INCOMPLETE_EXTENSION_SUPPORT'), []);
assert.ok((info.extensionsRequired ?? []).includes(EXTENSION), JSON.stringify(info));
assert.equal(issues.numErrors, 0, JSON.stringify(messages));
assert.equal(issues.numWarnings, 0, JSON.stringify(messages));

const {scene} = await new GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
scene.updateMatrixWorld(true);
const point = new Vector3();
const normal = new Vector3();
const uv = new Vector2();

function finite(row, width, label) {
  assert.equal(row.length, width, label);
  for (const value of row) assert.ok(Number.isFinite(value), `${label} ${value}`);
}

function near(found, want, label) {
  assert.ok(found.length > 0 && found.length === want.length, label);
  const width = want[0].length;
  for (const row of [...found, ...want]) finite(row, width, label);
  let worst = 0;
  found.forEach((row, index) => row.forEach((value, component) => {
    worst = Math.max(worst, Math.abs(value - want[index][component]));
  }));
  assert.ok(Number.isFinite(worst) && worst < 1e-5, `${label} peak ${worst}`);
  return worst;
}

function attributeRows(mesh, name, count, target) {
  const attribute = mesh.geometry.getAttribute(name);
  assert.equal(attribute?.count, count, name);
  return Array.from({length: count}, (_, index) => target.fromBufferAttribute(attribute, index).toArray());
}

function check(spec) {
  const mesh = scene.getObjectByName(spec.name);
  assert.equal(mesh?.isMesh, true, spec.name);
  const count = spec.world.length;
  assert.equal(spec.normals.length, count, spec.name);
  assert.equal(spec.uvs.length, count, spec.name);
  assert.equal(mesh.geometry.getAttribute('position')?.count, count, spec.name);
  near([mesh.position.toArray()], [spec.translation], `${spec.name} translation`);
  near([mesh.scale.toArray()], [spec.scale], `${spec.name} scale`);
  const rotation = [mesh.quaternion.x, mesh.quaternion.y, mesh.quaternion.z, mesh.quaternion.w];
  finite(rotation, 4, spec.name);
  assert.ok(Math.hypot(rotation[0], rotation[1], rotation[2], rotation[3] - 1) < 1e-8, spec.name);
  const worlds = Array.from({length: count}, (_, index) =>
    mesh.localToWorld(mesh.getVertexPosition(index, point)).toArray());
  near(attributeRows(mesh, 'normal', count, normal), spec.normals, `${spec.name} normal`);
  near(attributeRows(mesh, 'uv', count, uv), spec.uvs, `${spec.name} uv`);
  return near(worlds, spec.world, `${spec.name} world`);
}

const byte = scene.getObjectByName(expected.byte.name);
const short = scene.getObjectByName(expected.short.name);
assert.equal(byte.morphTargetInfluences?.length, 1);
finite(byte.morphTargetInfluences, 1, 'Byte weight');
assert.equal(byte.morphTargetInfluences[0], expected.byte.weight);
assert.ok(!short.morphTargetInfluences?.length);
const peaks = [check(expected.byte), check(expected.short)];
for (const value of peaks) assert.ok(Number.isFinite(value));
const peak = Math.max(...peaks);
console.log(`Three.js quantized vertices peak ${peak.toExponential(9)} m, validator ${version()} clean`);
