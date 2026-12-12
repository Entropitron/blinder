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
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), ''
);
assert.equal(scene.getObjectByName('Emitter').userData.blinder_runtime.id, 'kestrel.emitter');
const at = (name, y = 0) => scene.getObjectByName(name).localToWorld(new Vector3(0, y, 0)).toArray();
const mixer = new AnimationMixer(scene);
for (const [name, start] of [['Reach', 1], ['Return', 25]]) {
  const clip = animations.find(a => a.name === name);
  assert.equal(clip.duration, 1);
  const action = mixer.clipAction(clip);
  action.clampWhenFinished = true;
  action.setLoop(LoopOnce, 1).play();
  for (let i = 0; i <= 24; ++i) {
    mixer.setTime(i / 24);
    console.log('SAMPLE ' + JSON.stringify({
      frame: start + i, Elbow: at('Elbow'), Wrist: at('Wrist'), Emitter: at('Emitter'),
      tip: at('Tension', .16), anchor: at('Shoulder', .16),
    }));
  }
  action.stop();
}
