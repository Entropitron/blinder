// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// node coat_lod.mjs high.glb low.glb report.json
// CoatTail skins, same material, both directions. Distances are metres, not a pass/fail gate.

import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
import {AnimationMixer, LoopOnce, Triangle, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';

const BONES = ['Waist', 'Hem', 'Tail', 'Tip'];
const MATERIALS = ['Wool', 'Poppy'];
const hit = new Vector3();

async function load(path) {
  const bytes = await readFile(path);
  const gltf = await new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
  const groups = Object.fromEntries(MATERIALS.map(name => [name, []]));
  gltf.scene.traverse(mesh => {
    if (!mesh.isSkinnedMesh || mesh.parent?.name !== 'CoatTail') return;
    const names = mesh.skeleton.bones.map(bone => bone.name);
    if (names.length !== 4 || BONES.some(name => !names.includes(name))) return;
    assert.ok(groups[mesh.material?.name], mesh.material?.name);
    groups[mesh.material.name].push(mesh);
  });
  for (const name of MATERIALS) assert.ok(groups[name].length, `${path} ${name}`);
  assert.deepEqual(gltf.animations.map(clip => clip.name).sort(), ['Walk', 'Wave']);
  return {scene: gltf.scene, animations: gltf.animations, groups};
}

function play(model, name) {
  const clip = model.animations.find(item => item.name === name);
  assert.ok(clip && Math.abs(clip.duration - 1) < 1e-6, name);
  const mixer = new AnimationMixer(model.scene);
  const action = mixer.clipAction(clip).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  return mixer;
}

function capture(meshes) {
  const points = [], triangles = [];
  for (const mesh of meshes) {
    const index = mesh.geometry.index;
    const count = index ? index.count : mesh.geometry.attributes.position.count;
    const used = new Set();
    for (let face = 0; face < count; face += 3) {
      const corners = [0, 1, 2].map(k => {
        const id = index ? index.getX(face + k) : face + k;
        used.add(id);
        return mesh.getVertexPosition(id, new Vector3()).applyMatrix4(mesh.matrixWorld);
      });
      triangles.push(new Triangle(corners[0], corners[1], corners[2]));
      points.push(corners[0].clone().add(corners[1]).add(corners[2]).multiplyScalar(1 / 3));
      for (let edge = 0; edge < 3; edge++)
        points.push(corners[edge].clone().add(corners[(edge + 1) % 3]).multiplyScalar(.5));
    }
    for (const id of used)
      points.push(mesh.getVertexPosition(id, new Vector3()).applyMatrix4(mesh.matrixWorld));
  }
  assert.ok(points.length && triangles.length);
  return {points, triangles};
}

function directed(points, triangles) {
  let worst = 0;
  for (const point of points) {
    let best = Infinity;
    for (const triangle of triangles) {
      triangle.closestPointToPoint(point, hit);
      best = Math.min(best, hit.distanceTo(point));
    }
    worst = Math.max(worst, best);
  }
  return worst;
}

const [highPath, lowPath, reportPath] = process.argv.slice(2);
assert.ok(highPath && lowPath && reportPath, 'node coat_lod.mjs high.glb low.glb report.json');
const [high, low] = await Promise.all([load(highPath), load(lowPath)]);
const report = {};
for (const name of ['Walk', 'Wave', 'Mismatch']) {
  const mismatch = name === 'Mismatch';
  const mixers = [play(high, mismatch ? 'Walk' : name), play(low, mismatch ? 'Wave' : name)];
  const gap = {Wool: 0, Poppy: 0};
  for (let step = 0; step <= 48; step += mismatch ? 12 : 1) {
    for (const mixer of mixers) mixer.setTime(step / 48);
    high.scene.updateMatrixWorld(true);
    low.scene.updateMatrixWorld(true);
    for (const material of MATERIALS) {
      const a = capture(high.groups[material]), b = capture(low.groups[material]);
      gap[material] = Math.max(gap[material], directed(a.points, b.triangles), directed(b.points, a.triangles));
    }
  }
  for (const mixer of mixers) mixer.stopAllAction();
  report[name] = gap;
}
await writeFile(reportPath, JSON.stringify(report));
console.log(JSON.stringify(report));
