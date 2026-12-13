// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const data = await readFile(process.argv[2]);
const {issues} = await validateBytes(data);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
assert.equal(issues.truncated, false);
const skipped = issues.messages.filter(item => item.code === 'UNSUPPORTED_EXTENSION');
const {extensionsUsed} = JSON.parse(data.subarray(20, 20 + data.readUInt32LE(12)).toString());
const names = skipped.map(({pointer}) => {
  assert.match(pointer, /^\/extensionsUsed\/\d+$/);
  return extensionsUsed[Number(pointer.split('/')[2])];
});
assert.deepEqual(names, ['KHR_materials_diffuse_roughness'], `Unexpected validator skips: ${names}`);
console.log('Validator did not interpret:', names);
const {scene} = await new GLTFLoader().parseAsync(
  data.buffer.slice(data.byteOffset, data.byteOffset + data.length), '');
const mat = scene.getObjectByName('Flag').material;
assert.ok(mat.isMeshPhysicalMaterial);
for (const [key, value] of Object.entries({
  metalness: 0, roughness: .25, sheenRoughness: .7, specularIntensity: .9,
  clearcoat: .7, clearcoatRoughness: .1, ior: 1.46, transmission: .6,
  thickness: .12, attenuationDistance: 2.3, dispersion: .025,
  iridescence: .3, iridescenceIOR: 1.32, iridescenceThicknessMinimum: 135,
  iridescenceThicknessMaximum: 407, anisotropy: .45, anisotropyRotation: -1.2,
  diffuseRoughness: .36, emissiveIntensity: 3.2,
})) assert.equal(mat[key], value, key);
assert.deepEqual(mat.sheenColor.toArray(), [.2, .4, .7]);
assert.deepEqual(mat.specularColor.toArray(), [.4, .5, .6]);
assert.deepEqual(mat.attenuationColor.toArray(), [.1, .4, .6]);
assert.deepEqual(mat.emissive.toArray(), [.1, .2, .3]);
console.log('Three.js: 11 physical material extension parameter groups loaded');
