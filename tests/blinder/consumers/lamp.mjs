// SPDX-FileCopyrightText: 2026 Blinder Contributors
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Load the exact delivered bytes in a runtime unrelated to Blinder.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const root = process.argv[2];
for (const [profile, file] of [['gltf_glb', 'asset.glb'], ['gltf_glb', 'ink.glb'],
                               ['gltf_game', 'asset.glb'], ['gltf_separate', 'asset.gltf']]) {
  const dir = join(root, profile);
  const data = await readFile(join(dir, file));
  const {issues} = await validateBytes(data, {
    uri: file,
    externalResourceFunction: uri => readFile(join(dir, decodeURIComponent(uri))),
  });
  assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
  if (profile === 'gltf_separate') continue;

  const {scene, animations} = await new GLTFLoader().parseAsync(
    data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength), ''
  );
  const socket = scene.getObjectByName('BulbSocket');
  assert.equal(socket.parent.name, 'Hinge');
  assert.equal(socket.userData.blinder_runtime.id, 'lamp.socket');
  assert.equal(socket.userData.blinder_runtime.components['game:socket'].accepts, 'bulb');
  assert.equal(scene.userData.blinder_runtime.components['game:event'].action, 'switch');
  const shade = scene.getObjectByName('Shade').material;
  if (file === 'ink.glb') {
    assert.equal(shade.isMeshBasicMaterial, true);
    assert.equal(scene.getObjectByName('Stand').material.isMeshStandardMaterial, true);
  } else {
    assert.ok(Math.abs(shade.color.b - .5) < .0001);
  }
  assert.equal(animations.length, 1);
  const clip = animations[0];
  const mixer = new AnimationMixer(scene);
  const action = mixer.clipAction(clip);
  action.setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  const start = clip.tracks[0].times[0];
  if (profile === 'gltf_game') assert.equal(start, 0);
  assert.ok(Math.abs(clip.duration - start - 1) < 0.0001);
  for (let frame = 0; frame <= 24; ++frame) {
    mixer.setTime(start + frame / 24);
    const angle = frame / 24 * Math.PI / 3;
    const expected = new Vector3(
      .075 * Math.cos(angle) + .04 * Math.sin(angle),
      .36 + .04 * Math.cos(angle) - .075 * Math.sin(angle), 0
    );
    const distance = socket.getWorldPosition(new Vector3()).distanceTo(expected);
    assert.ok(distance < .001, `socket drift at frame ${frame + 1}: ${distance} m`);
  }
}
