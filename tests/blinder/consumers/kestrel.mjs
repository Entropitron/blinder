// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

async function load(path) {
  const bytes = await readFile(path);
  const {issues} = await validateBytes(bytes);
  assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages));
  return new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
}

// Pair each original surface with its range in the merged primitive. Check
// connectivity and UVs once, then evaluate actual skin deformation each frame.
function matchGeometry(original, packed) {
  const parts = new Map();
  const ranges = [];
  original.traverse(obj => {
    if (!obj.isMesh) return;
    const pivot = obj.name === 'Tension' ? obj : obj.parent;
    parts.set(`${pivot.name}:${obj.material.name}`, obj);
  });
  let draws = 0;
  packed.traverse(obj => {
    if (!obj.isMesh) return;
    ++draws;
    assert.ok(obj.isSkinnedMesh);
    const {skinIndex, skinWeight, position, uv} = obj.geometry.attributes;
    let start = 0, triangleIndex = 0;
    while (start < position.count) {
      const joint = skinIndex.getX(start);
      const key = `${obj.skeleton.bones[joint].name}:${obj.material.name}`;
      const part = parts.get(key);
      assert.ok(part, key);
      parts.delete(key);
      const attrs = part.geometry.attributes;
      for (let i = 0; i < attrs.position.count; ++i) {
        assert.equal(skinIndex.getX(start+i), joint);
        assert.equal(skinWeight.getX(start+i), 1);
        assert.equal(uv.getX(start+i), attrs.uv.getX(i));
        assert.equal(uv.getY(start+i), attrs.uv.getY(i));
      }
      for (let i = 0; i < part.geometry.index.count; ++i) {
        assert.equal(obj.geometry.index.getX(triangleIndex++), part.geometry.index.getX(i) + start);
      }
      ranges.push({part, obj, start});
      start += attrs.position.count;
    }
    assert.equal(triangleIndex, obj.geometry.index.count);
  });
  assert.equal(parts.size, 0);
  assert.equal(draws, 4);
  return ranges;
}

const {scene, animations} = await load(process.argv[2]);
const original = process.argv[3] && await load(process.argv[3]);
const ranges = original ? matchGeometry(original.scene, scene) : [];
const reference = original && new AnimationMixer(original.scene);
const desktop = new Vector3(), mobile = new Vector3();
let maxDelta = 0, comparisons = 0;
assert.equal(scene.getObjectByName('Emitter').userData.blinder_runtime.id, 'kestrel.emitter');
const at = (name, y = 0) => scene.getObjectByName(name).localToWorld(new Vector3(0, y, 0)).toArray();
const mixer = new AnimationMixer(scene);
for (const [name, start] of [['Reach', 1], ['Return', 25]]) {
  const clip = animations.find(a => a.name === name);
  assert.equal(clip.duration, 1);
  const action = mixer.clipAction(clip);
  action.clampWhenFinished = true;
  action.setLoop(LoopOnce, 1).play();
  const baseline = reference?.clipAction(original.animations.find(a => a.name === name));
  if (baseline) {
    baseline.clampWhenFinished = true;
    baseline.setLoop(LoopOnce, 1).play();
  }
  for (let i = 0; i <= 24; ++i) {
    mixer.setTime(i / 24);
    if (reference) {
      reference.setTime(i / 24);
      original.scene.updateMatrixWorld(true);
      scene.updateMatrixWorld(true);
      for (const {part, obj, start} of ranges) {
        for (let v = 0; v < part.geometry.attributes.position.count; ++v) {
          part.getVertexPosition(v, desktop).applyMatrix4(part.matrixWorld);
          obj.getVertexPosition(start+v, mobile).applyMatrix4(obj.matrixWorld);
          maxDelta = Math.max(maxDelta, desktop.distanceTo(mobile));
          ++comparisons;
        }
      }
    }
    console.log('SAMPLE ' + JSON.stringify({
      frame: start + i, Elbow: at('Elbow'), Wrist: at('Wrist'), Emitter: at('Emitter'),
      tip: at('Tension', .16), anchor: at('Shoulder', .16),
    }));
  }
  action.stop();
  baseline?.stop();
}
if (original) {
  console.log(`Compared ${comparisons} vertex positions; max deformation error ${maxDelta*1000} mm`);
  assert.ok(maxDelta < 1e-5, `Batched geometry deviates by ${maxDelta} m`);
}
