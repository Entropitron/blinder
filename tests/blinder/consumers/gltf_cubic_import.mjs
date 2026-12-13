// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {validateBytes} from 'gltf-validator';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';

const bytes = await readFile(process.argv[2]);
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages));
const {scene, animations} = await new GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const mixer = new AnimationMixer(scene);
const action = mixer.clipAction(animations[0]).setLoop(LoopOnce, 1);
action.clampWhenFinished = true;
action.play();
const samples = JSON.parse(await readFile(process.argv[3], 'utf8'));
let peak = 0;
assert.equal(scene.getObjectByName('Flag').skeleton.bones.length, 1);
for (const {seconds, Shape, Rail, Flag} of samples) {
  mixer.setTime(seconds);
  scene.updateMatrixWorld(true);
  for (const [name, reference] of Object.entries({Shape, Rail, Flag})) {
    const mesh = scene.getObjectByName(name);
    assert.equal(mesh.geometry.attributes.position.count, reference.length);
    for (const [i, [x, y, z]] of reference.entries()) {
      const point = mesh.getVertexPosition(i, new Vector3()).applyMatrix4(mesh.matrixWorld);
      // Expected coordinates are in the Z-up scene.
      peak = Math.max(peak, Math.hypot(point.x - x, -point.z - y, point.y - z));
    }
  }
}
assert.ok(peak < 1e-5, `Three.js cubic world-space error ${peak} m`);
console.log(`Three.js: ${samples.length} cubic morph, TRS and skin poses, peak ${peak} m`);
