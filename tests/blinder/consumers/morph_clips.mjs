// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const bytes = await readFile(process.argv[2]);
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages));
const {scene, animations} = await new GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const mesh = scene.getObjectByName('Mask');
const mixed = process.argv[3] === 'mixed';
if (mixed) {
  assert.ok(mesh.parent.isBone);
  assert.equal(mesh.parent.name, 'Head');
  assert.equal(scene.children.filter(c => c.isSkinnedMesh).length, 1);
}
assert.deepEqual(mesh.morphTargetDictionary, {Blink: 0, Smile: 1});
const {attributes, morphAttributes} = mesh.geometry;
const close = (a, b) => assert.ok(Math.abs(a - b) < 1e-6, `${a} != ${b}`);
// Play the later take first. A stale value from the other take cannot supply its initial pose.
for (const [name, start, end] of [['Second', 4, 12], ['First', 0, 4]]) {
  const mixer = new AnimationMixer(scene);
  const clip = animations.find(a => a.name === name);
  close(clip.duration, (end - start) / 24);
  const action = mixer.clipAction(clip).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  for (let t = start; t <= end; t += .5) {
    mixer.setTime((t - start) / 24);
    close(mesh.position.x, t * .01);
    if (mixed) close(mesh.getWorldPosition(new Vector3()).y, 2 + t * .02);
    const weights = [t / 12, Math.abs(t - 6) / 6];
    for (const [i, weight] of weights.entries()) {
      close(mesh.morphTargetInfluences[i], weight);
      const delta = morphAttributes.position[i];
      let moved = 0;
      for (let j = 0; j < delta.count; j++) {
        if (!delta.getY(j)) continue;
        const actual = mesh.getVertexPosition(j, new Vector3());
        close(actual.y - attributes.position.getY(j), weight * .5);
        if (mixed) close(mesh.localToWorld(actual).y, 2 + t * .02 + attributes.position.getY(j) + weight * .5);
        moved++;
      }
      assert.ok(moved > 0);
    }
  }
  mixer.stopAllAction();
}
