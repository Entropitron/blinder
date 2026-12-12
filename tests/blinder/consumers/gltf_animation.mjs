// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {ImportMeshAsync, NullEngine, Scene} from '@babylonjs/core';
import '@babylonjs/loaders/glTF/index.js';
import {validateBytes} from 'gltf-validator';

const bytes = new Uint8Array(await readFile(process.argv[2]));
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
const engine = new NullEngine();
const scene = new Scene(engine);
scene.useRightHandedSystem = true;
const {animationGroups, meshes} = await ImportMeshAsync(bytes, scene, {pluginExtension: '.glb'});
const flag = meshes.find(mesh => mesh.name === 'Flag');
const clip = animationGroups.find(group => group.name === 'Change');
clip.stop();
clip.start(false);
clip.pause();
function near(value, expected) {
  assert.ok(Math.abs(value - expected) < 1e-6, `${value} != ${expected}`);
}
for (let i = 0; i <= 16; i++) {
  const u = i / 16;
  clip.goToFrame(clip.to * u);
  near(flag.position.x, 2*u*(1 + u - u*u));
  near(flag.scaling.y, .5 <= u && u < 1 ? 2 : 1);
  near(Math.abs(flag.rotationQuaternion.z), Math.sin(u * Math.PI / 3));
  near(flag.morphTargetManager.getTarget(0).influence, u);
  near(flag.morphTargetManager.getTarget(1).influence, 1-u);
  near(flag.material.roughness, .25 + .5*u);
}
console.log('Babylon.js: 17 poses, TRS, two morphs and material pointer OK');
scene.dispose();
engine.dispose();
