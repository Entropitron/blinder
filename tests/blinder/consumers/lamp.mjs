// SPDX-FileCopyrightText: 2026 Blinder Contributors
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Load the exact delivered bytes in a runtime unrelated to Blinder.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {AnimationMixer, Box3, LoadingManager, LoopOnce, Quaternion, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const root = process.argv[2];
function checkMotion(scene, animations, split) {
  const hinge = scene.getObjectByName('Hinge');
  const socket = scene.getObjectByName('BulbSocket');
  const axis = new Vector3(0, 0, -1);
  assert.equal(animations.length, split ? 2 : 1, 'missing motion');
  if (split) assert.deepEqual(animations.map(a => a.name), ['Lower', 'Dip']);
  for (const [index, clip] of animations.entries()) {
    const mixer = new AnimationMixer(scene);
    const action = mixer.clipAction(clip);
    action.setLoop(LoopOnce, 1);
    action.clampWhenFinished = true;
    action.play();
    const start = clip.tracks[0].times[0];
    const frames = split ? 12 : 24;
    assert.ok(Math.abs(clip.duration - start - frames / 24) < .0001);
    for (let frame = 0; frame <= frames; ++frame) {
      mixer.setTime(start + frame / 24);
      const angle = (index * frames + frame) / 24 * Math.PI / 3;
      const pivot = new Vector3(0, .36, 0);
      const expected = new Vector3(.075, .04, 0).applyAxisAngle(axis, angle).add(pivot);
      assert.ok(hinge.getWorldPosition(new Vector3()).distanceTo(pivot) < .001, 'broken pivot');
      const rotation = hinge.getWorldQuaternion(new Quaternion()).normalize();
      assert.ok(rotation.angleTo(new Quaternion().setFromAxisAngle(axis, angle)) < Math.PI / 360,
                `incorrect hinge angle at frame ${frame}`);
      const distance = socket.getWorldPosition(new Vector3()).distanceTo(expected);
      assert.ok(distance < .001, `socket drift at frame ${frame + 1}: ${distance} m`);
      if (index === 0 && frame === 0) {
        const bounds = new Box3().setFromObject(scene, true);
        assert.ok(Math.abs(bounds.max.y - bounds.min.y - .42) < .001);
      }
    }
    mixer.stopAllAction();
    mixer.uncacheRoot(scene);
  }
}

for (const [profile, file] of [['gltf_glb', 'asset.glb'], ['gltf_glb', 'ink.glb'],
                               ['hinge_clips', 'asset.glb'],
                               ['gltf_game', 'asset.glb'], ['gltf_separate', 'asset.gltf']]) {
  const dir = join(root, profile);
  const data = await readFile(join(dir, file));
  const {issues} = await validateBytes(data, {
    uri: file,
    externalResourceFunction: uri => readFile(join(dir, decodeURIComponent(uri))),
  });
  assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
  const manager = new LoadingManager();
  if (profile === 'gltf_separate') {
    // Node fetch can't open files. Resolve only the package's original
    // side buffers, without changing the glTF JSON passed to the loader.
    globalThis.ProgressEvent ??= class extends Event {};
    const resources = new Map();
    for (const {uri} of JSON.parse(data).buffers) {
      const bytes = await readFile(join(dir, decodeURIComponent(uri)));
      resources.set(uri, `data:application/octet-stream;base64,${bytes.toString('base64')}`);
    }
    manager.setURLModifier(uri => {
      assert.ok(resources.has(uri), `unexpected dependency: ${uri}`);
      return resources.get(uri);
    });
  }

  const {scene, animations} = await new GLTFLoader(manager).parseAsync(
    data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength), ''
  );
  const socket = scene.getObjectByName('BulbSocket');
  assert.equal(socket.parent.name, 'Hinge');
  assert.equal(socket.userData.blinder_runtime.id, 'lamp.socket');
  assert.equal(socket.userData.blinder_runtime.components['game:socket'].accepts, 'bulb');
  assert.deepEqual(scene.userData.blinder_runtime.components['game:event'], {action: 'switch', time_seconds: .5});
  assert.deepEqual(scene.getObjectByName('Base').userData.blinder_runtime.components['game:collider'],
                   {shape: 'cylinder', radius_m: .09, height_m: .02});
  const shade = scene.getObjectByName('Shade').material;
  if (file === 'ink.glb') {
    assert.equal(shade.isMeshBasicMaterial, true);
    assert.equal(scene.getObjectByName('Stand').material.isMeshStandardMaterial, true);
  } else {
    assert.ok(Math.abs(shade.color.b - .5) < .0001);
  }
  const split = profile === 'hinge_clips';
  checkMotion(scene, animations, split);
  if (split || profile === 'gltf_game') {
    for (const clip of animations) assert.equal(clip.tracks[0].times[0], 0);
    assert.throws(() => checkMotion(scene, animations.slice(1), split), /missing motion/);
    const shifted = scene.clone();
    shifted.getObjectByName('Hinge').position.x += .002;
    assert.throws(() => checkMotion(shifted, animations, split), /broken pivot/);
  }
}
