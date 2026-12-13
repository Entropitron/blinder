// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {dirname, join} from 'node:path';
import {validateBytes} from 'gltf-validator';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';

const manifest = process.argv[2];
const cases = JSON.parse(await readFile(manifest, 'utf8'));
assert.ok(cases.length);
for (const {file, samples} of cases) {
  const bytes = await readFile(join(dirname(manifest), file));
  const {issues} = await validateBytes(bytes);
  assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages));
  assert.equal(issues.truncated, false);
  const {scene, animations} = await new GLTFLoader().parseAsync(
    bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
  const mesh = scene.getObjectByProperty('isSkinnedMesh', true);
  assert.equal(mesh.skeleton.bones.length, 2);
  const mixer = new AnimationMixer(scene);
  const action = mixer.clipAction(animations[0]).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  let peak = 0;
  assert.ok(samples.length > 2);
  for (const [time, expected] of samples) {
    mixer.setTime(time);
    scene.updateMatrixWorld(true);
    assert.equal(mesh.geometry.attributes.position.count, expected.length);
    for (const [i, reference] of expected.entries()) {
      const p = mesh.getVertexPosition(i, new Vector3()).applyMatrix4(mesh.matrixWorld);
      peak = Math.max(peak, p.distanceTo(new Vector3(...reference)));
    }
  }
  assert.ok(peak < 1e-5, `${file}: ${peak} m`);
  console.log(`Three.js ${file}: ${samples.length} poses, peak ${peak} m`);
}
