// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Khronos glTF Validator 2.0.0-dev.3.10, Three.js 0.187.0, and Babylon.js 9.39.0.
// Retroreflection is not applied by either loader. Three.js keeps official and
// underscore splat attributes on the POINTS geometry. Babylon.js builds a
// GaussianSplattingMesh and keeps the behavior-graph document.

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {ImportMeshAsync, NullEngine, Scene} from '@babylonjs/core';
import '@babylonjs/loaders/glTF/index.js';
import {GetKHRInteractivityImportResult} from '@babylonjs/loaders/glTF/2.0/Extensions/KHR_interactivity.js';
import {validateBytes} from 'gltf-validator';

const bytes = new Uint8Array(await readFile(process.argv[2]));
const {issues} = await validateBytes(bytes);
assert.equal(issues.truncated, false);
const errors = issues.messages.filter((item) => item.severity === 0);
assert.deepEqual(errors.map((item) => item.pointer).sort(), [
  '/meshes/0/primitives/1/attributes/KHR_gaussian_splatting:OPACITY',
  '/meshes/0/primitives/1/attributes/KHR_gaussian_splatting:ROTATION',
  '/meshes/0/primitives/1/attributes/KHR_gaussian_splatting:SCALE',
  '/meshes/0/primitives/1/attributes/KHR_gaussian_splatting:SH_DEGREE_0_COEF_0',
  '/meshes/0/primitives/1/attributes/SH_DEGREE_0_COEF_0',
], JSON.stringify(errors));
assert.ok(errors.every((item) => item.code === 'MESH_PRIMITIVE_INVALID_ATTRIBUTE'));

function document() {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const length = view.getUint32(12, true);
  return JSON.parse(new TextDecoder().decode(bytes.subarray(20, 20 + length)));
}

const doc = document();
const skipped = issues.messages.filter((item) => item.code === 'UNSUPPORTED_EXTENSION').map(({pointer}) => {
  assert.match(pointer, /^\/extensionsUsed\/\d+$/);
  return doc.extensionsUsed[Number(pointer.split('/')[2])];
});
assert.deepEqual(skipped.sort(), [
  'KHR_gaussian_splatting',
  'KHR_interactivity',
  'KHR_materials_retroreflection',
]);

const parsed = await new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
let splat = null;
let tape = null;
parsed.scene.traverse((object) => {
  const rotation = object.geometry?.getAttribute?.('khr_gaussian_splatting:rotation');
  if (rotation) splat = object;
  if (object.material?.name === 'Tape') tape = object.material;
});
function near(actual, expected, label) {
  assert.ok(Math.abs(actual - expected) < 1e-5, `${label}: ${actual} vs ${expected}`);
}
assert.ok(splat, 'Three.js did not keep the splat rotation attribute');
near(splat.geometry.getAttribute('khr_gaussian_splatting:rotation').getW(0), 1, 'rotation');
near(splat.geometry.getAttribute('khr_gaussian_splatting:scale').getY(0), 0.2, 'scale');
near(splat.geometry.getAttribute('khr_gaussian_splatting:opacity').getX(0), 0.5, 'opacity');
near(splat.geometry.getAttribute('khr_gaussian_splatting:sh_degree_0_coef_0').getX(0), 0.2, 'sh');
near(splat.geometry.getAttribute('_rotation').getW(0), 1, 'alias rotation');
near(splat.geometry.getAttribute('_scale').getX(0), 0.1, 'alias scale');
near(splat.geometry.getAttribute('_opacity').getX(0), 0.5, 'alias opacity');
near(splat.geometry.getAttribute('sh_degree_0_coef_0').getX(0), 0.2, 'alias sh');
assert.ok(tape);
assert.notEqual(tape.retroreflectivity, 0.8);

const interactiveBytes = new Uint8Array(await readFile(process.argv[3]));
const engine = new NullEngine();
const scene = new Scene(engine);
scene.useRightHandedSystem = true;
const imported = await ImportMeshAsync(interactiveBytes, scene, {pluginExtension: '.glb'});
assert.ok(imported.meshes.length > 0, imported.meshes.map((mesh) => mesh.name).join(', '));
const interactivity = GetKHRInteractivityImportResult(scene);
assert.equal(interactivity.document.defaultGraphIndex, 0);
assert.equal(interactivity.document.graphs.length, 1);
const behavior = interactivity.document.graphs[0];
assert.equal(behavior.declarations.length, 1);
assert.equal(behavior.declarations[0].operation, 'event/onStart');
assert.equal(behavior.source.nodes.length, 1);
assert.equal(behavior.source.variables.length, 1);
assert.equal(behavior.source.events[0].id, 'tick');
assert.equal(behavior.source.types.length, 1);
scene.dispose();
engine.dispose();
console.log('Validator reports the splat attribute names; Three.js read splat attributes; Babylon.js read the behavior graph');
