// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// node courier_coat.mjs asset.glb [samples.json]
// CoatTail skin, Y-up world samples for frames 1..49. Inner edge stays on the wool.

import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
import {AnimationMixer, LoopOnce, Matrix4, Triangle, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';
const BONES = ['Waist', 'Hem', 'Tail', 'Tip'];
const XS = [-.068, 0, .068], PIN_Y = .030, PIN_Z = .0975;
const scratch = new Vector3(), other = new Vector3(), hit = new Vector3();
const tri = new Triangle(new Vector3(), new Vector3(), new Vector3());

const bytes = await readFile(process.argv[2]);
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors + issues.numWarnings, 0);
const gltf = await new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const coats = [], wool = [];
gltf.scene.traverse(mesh => {
  if (!mesh.isSkinnedMesh) return;
  const names = mesh.skeleton.bones.map(bone => bone.name);
  if (names.length === 4 && BONES.every(name => names.includes(name))) coats.push(mesh);
  else if (mesh.material?.name === 'Wool') wool.push(mesh);
});
coats.sort((p, q) => p.name.localeCompare(q.name));
const pelvis = gltf.scene.getObjectByName('Pelvis');
assert.ok(coats.length && wool.length && pelvis && coats.every(mesh => mesh.parent?.name === 'CoatTail'));
assert.deepEqual(gltf.animations.map(clip => clip.name).sort(), ['Walk', 'Wave']);
const yoke = [], tip = [], inner = [];
let blended = 0, triple = 0, count = 0;
for (const mesh of coats) {
  const weight = mesh.geometry.attributes.skinWeight, index = mesh.geometry.attributes.skinIndex, bones = mesh.skeleton.bones;
  for (let i = 0; i < weight.count; i++) {
    let best = '', influence = 0, strong = 0, waist = 0;
    for (let slot = 0; slot < 4; slot++) {
      const value = weight.getComponent(i, slot), bone = bones[index.getComponent(i, slot)].name;
      if (value > .02) strong++;
      if (value > influence) { influence = value; best = bone; }
      if (bone === 'Waist') waist += value;
    }
    count++;
    if (strong >= 2) blended++;
    if (strong >= 3) triple++;
    if (best === 'Waist') yoke.push({mesh, i});
    if (best === 'Tip') tip.push({mesh, i});
    if (waist > .98) inner.push({mesh, i});
  }
}
assert.ok(blended > count / 2 && triple > 0 && yoke.length && tip.length && inner.length);
const center = group => {
  const acc = new Vector3();
  for (const item of group) acc.add(item.mesh.getVertexPosition(item.i, scratch).applyMatrix4(item.mesh.matrixWorld));
  return acc.multiplyScalar(1 / group.length);
};
const faceGap = point => {
  let best = 1e9;
  for (const mesh of wool) for (let t = 0, index = mesh.geometry.index; t < index.count; t += 3) {
    [tri.a, tri.b, tri.c].forEach((corner, k) => mesh.getVertexPosition(index.getX(t + k), corner).applyMatrix4(mesh.matrixWorld));
    tri.closestPointToPoint(point, hit);
    best = Math.min(best, hit.distanceTo(point));
  }
  return best;
};
const play = name => {
  const mixer = new AnimationMixer(gltf.scene);
  const action = mixer.clipAction(gltf.animations.find(clip => clip.name === name)).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  return mixer;
};
const frames = [], inv = new Matrix4(), pins = new Map();
let rest, swing = 0, loop = 0, gap = 0, drift = 0;
for (const [name, first, last] of [['Walk', 1, 25], ['Wave', 25, 49]]) {
  const mixer = play(name);
  for (let frame = first; frame <= last; frame++) {
    mixer.setTime((frame - first) / 24);
    gltf.scene.updateMatrixWorld(true);
    inv.copy(pelvis.matrixWorld).invert();
    const points = [];
    for (const mesh of coats) for (let i = 0; i < mesh.geometry.attributes.position.count; i++) {
      mesh.getVertexPosition(i, scratch).applyMatrix4(mesh.matrixWorld);
      points.push([scratch.x, scratch.y, scratch.z]);
    }
    const relative = center(tip).sub(center(yoke));
    if (!rest) rest = relative.clone();
    else swing = Math.max(swing, relative.distanceTo(rest));
    // Identify the three seam pins once. Never discard a pin because it drifted.
    if (frame === 1) {
      for (const item of inner) {
        item.mesh.getVertexPosition(item.i, other).applyMatrix4(item.mesh.matrixWorld).applyMatrix4(inv);
        if (Math.abs(other.y - PIN_Y) > 1e-4 || Math.abs(other.z - PIN_Z) > 1e-4) continue;
        const x = XS.find(candidate => Math.abs(candidate - other.x) < 1e-4);
        assert.ok(x !== undefined, other.x);
        pins.set(item, x);
      }
      assert.deepEqual([...new Set(pins.values())].sort((p, q) => p - q), XS);
    }
    for (const [item, x] of pins) {
      item.mesh.getVertexPosition(item.i, scratch).applyMatrix4(item.mesh.matrixWorld);
      other.copy(scratch).applyMatrix4(inv);
      drift = Math.max(drift, Math.hypot(other.x - x, other.y - PIN_Y, other.z - PIN_Z));
      gap = Math.max(gap, faceGap(scratch));
    }
    if (frame === 25 || frame === 49) {
      for (let i = 0; i < points.length; i++)
        loop = Math.max(loop, scratch.fromArray(points[i]).distanceTo(other.fromArray(frames[0].points[i])));
    }
    if (frames.length < frame) frames.push({frame, points});
  }
  mixer.stopAllAction();
}
assert.equal(frames.length, 49);
assert.ok(swing > rest.length() * .15 && loop < 1e-4 && drift < 1e-4 && gap < 1e-4, `bend ${swing} loop ${loop} drift ${drift} gap ${gap}`);
if (process.argv[3]) await writeFile(process.argv[3], JSON.stringify({
  schema: 'blinder.courier_coat/1', up: 'Y',
  meshes: coats.map(mesh => ({name: mesh.name, count: mesh.geometry.attributes.position.count})), frames,
}));
console.log('Three.js coat:', {count, blended, triple, swing, loop, drift, gap});
