// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const bytes = new Uint8Array(await readFile(process.argv[2]));
const expected = JSON.parse(await readFile(process.argv[3], 'utf8'));
const {issues} = await validateBytes(bytes);
const warnings = (issues.messages ?? []).filter(message => message.severity === 1).map(message => message.code);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
assert.deepEqual(warnings.sort(), [...expected.warnings].sort(), JSON.stringify(issues.messages));

const {scene, animations} = await new GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const mesh = scene.getObjectByName('Skin');
assert.equal(mesh.morphTargetInfluences[0], 0.5);
assert.deepEqual(mesh.position.toArray(), [8, 3, 1]);
assert.deepEqual(mesh.scale.toArray(), [4, 2, 2]);
const point = new Vector3();

function world(index) {
  return mesh.localToWorld(mesh.getVertexPosition(index, point)).toArray();
}

function near(found, want) {
  found.forEach((row, i) => row.forEach((value, c) => {
    assert.ok(Math.abs(value - want[i][c]) < 1e-4, `${found} != ${want}`);
  }));
}

// Rest pose: no clip. localToWorld cancels Skin's world matrix, which includes the ignored TRS.
near(expected.order.map(world), expected.rest[0]);
const mixer = new AnimationMixer(scene);
const action = mixer.clipAction(animations[0]).setLoop(LoopOnce, 1);
action.clampWhenFinished = true;
action.play();
for (const [i, time] of expected.seconds.entries()) {
  mixer.setTime(time);
  scene.updateMatrixWorld(true);
  near(expected.order.map(world), expected.animated[i]);
}
console.log('Three.js skinned vertices match the analytic world pose');
