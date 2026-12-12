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

const {scene, animations} = await load(process.argv[2]);
const dense = process.argv[4] && await load(process.argv[4]);
const pairs = [];
if (dense) {
  const meshes = [];
  dense.scene.traverse(m => { if (m.isMesh) meshes.push(m); });
  scene.traverse(m => {
    if (!m.isMesh) return;
    const ref = meshes.shift();
    assert.equal(m.name, ref.name);
    assert.equal(m.geometry.attributes.position.count, ref.geometry.attributes.position.count);
    pairs.push([m, ref]);
  });
  assert.equal(meshes.length, 0);
}
const motion = scene.userData.blinder_runtime.components['game:locomotion'].Walk;
const stride = Number(process.argv[3] ?? .44);
assert.ok(new Vector3(...motion.translation_m_yup).distanceTo(new Vector3(0, 0, -stride)) < 1e-6);
assert.deepEqual(motion.stance_phase, {L: [0, .5], R: [.5, 1]});
const eyes = scene.getObjectByName('Eyes');
assert.deepEqual(eyes.morphTargetDictionary, {Blink: 0, Glance: 1});
assert.equal(eyes.parent.name, 'Head');
const soles = {L: [], R: []};
const attachment = scene.getObjectByName('SocketTag');
assert.equal(attachment.parent.name, 'Bag');
const offset = new Vector3(.008, -.215, -.052);
const checkedLegs = new Set();
let bindError = 0;
scene.traverse(mesh => {
  if (!mesh.isSkinnedMesh) return;
  assert.equal(mesh.skeleton.bones.length, mesh.skeleton.boneInverses.length);
  for (const [index, joint] of mesh.skeleton.bones.entries()) {
    const inverse = mesh.skeleton.boneInverses[index];
    assert.ok(Math.abs(inverse.determinant() - 1) < 1e-5);
    const parent = mesh.skeleton.bones.indexOf(joint.parent);
    if (parent >= 0 && /^(Ankle|Knee)_/.test(joint.name)) {
      const bind = inverse.clone().invert().premultiply(mesh.skeleton.boneInverses[parent]);
      checkedLegs.add(joint.name);
      const length = joint.name.startsWith('Ankle') ? (process.argv[3] ? .315 : .34) : (process.argv[3] ? .295 : .36);
      bindError = Math.max(bindError, Math.abs(new Vector3().setFromMatrixPosition(bind).length() - length));
    }
  }
  const {skinWeight, skinIndex} = mesh.geometry.attributes;
  for (let i = 0; i < skinIndex.count; i++) {
    assert.equal(skinWeight.getX(i), 1);
    const joint = mesh.skeleton.bones[skinIndex.getX(i)];
    const match = /^(Ankle|Ball)_([LR])$/.exec(joint.name);
    if (match) soles[match[2]].push({mesh, i});
  }
});

function play({scene, animations}, name) {
  const clip = animations.find(a => a.name === name);
  assert.ok(Math.abs(clip.duration - 1) < 1e-6);
  const mixer = new AnimationMixer(scene);
  const action = mixer.clipAction(clip).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  return mixer;
}

let worst = 0, surfaceError = 0, compared = 0;
const point = new Vector3(), reference = new Vector3();
for (const name of ['Wave', 'Walk']) {
  const mixer = play({scene, animations}, name);
  const original = dense && play(dense, name);
  const plants = {};
  for (let i = 0; i <= 48; i++) {
    const phase = i / 48;
    mixer.setTime(phase);
    scene.updateMatrixWorld(true);
    if (original) {
      original.setTime(phase);
      dense.scene.updateMatrixWorld(true);
      for (const [mesh, ref] of pairs) {
        for (let j = 0; j < mesh.geometry.attributes.position.count; j++) {
          mesh.getVertexPosition(j, point).applyMatrix4(mesh.matrixWorld);
          ref.getVertexPosition(j, reference).applyMatrix4(ref.matrixWorld);
          surfaceError = Math.max(surfaceError, point.distanceTo(reference));
          ++compared;
        }
      }
    }
    assert.ok(attachment.getWorldPosition(new Vector3()).distanceTo(
      attachment.parent.localToWorld(offset.clone())) < 1e-6);
    const tick = i / 2;
    const peak = name === 'Walk' ? 9 : 5;
    const blink = Math.max(0, Math.min(1 + tick - peak, 1 - (tick - peak) / 2));
    const glance = name === 'Walk' ? 0 : Math.min(tick / 6, 1, (24 - tick) / 6);
    const [b, g] = eyes.morphTargetInfluences;
    assert.ok(Math.abs(b - blink) < 1e-5 && Math.abs(g - glance) < 1e-5);
    const position = eyes.geometry.attributes.position;
    for (let j = 0; j < position.count; j++) {
      const p = eyes.getVertexPosition(j, new Vector3());
      assert.ok(Math.abs(p.x - position.getX(j) + .009 * glance) < 1e-6);
      assert.ok(Math.abs(p.y - position.getY(j) * (1 - .89 * blink)) < 1e-6);
    }
    if (name === 'Wave' && i === 24) {
      const hand = scene.getObjectByName('Wrist_L').getWorldPosition(new Vector3());
      assert.ok(hand.y > eyes.getWorldPosition(new Vector3()).y, 'Wave must raise the hand above the eyes');
    }
    const travel = new Vector3().fromArray(motion.translation_m_yup).multiplyScalar(name === 'Walk' ? phase : 0);
    for (const side of ['L', 'R']) {
      const [a, z] = motion.stance_phase[side];
      if (name === 'Walk' && (phase < a || phase > z)) continue;
      assert.ok(soles[side].length > 50);
      const vertices = soles[side].map(({mesh, i}) =>
        mesh.localToWorld(mesh.getVertexPosition(i, new Vector3())).add(travel));
      plants[side] ??= vertices;
      assert.ok(Math.abs(Math.min(...vertices.map(p => p.y))) < .001);
      for (const [j, point] of vertices.entries()) {
        worst = Math.max(worst, point.distanceTo(plants[side][j]));
      }
    }
  }
  mixer.stopAllAction();
  original?.stopAllAction();
}
if (dense) {
  console.log('Dense vs reduced:', compared, 'positions; maximum deviation (mm)', surfaceError * 1000);
  assert.ok(compared > 100000 && surfaceError < .0002);
}
console.log('Three.js: peak world-space planted shoe drift (mm)', worst * 1000);
console.log('Peak leg bind length error (mm)', bindError * 1000);
assert.ok(bindError < 1e-5);
assert.equal(checkedLegs.size, 4);
assert.ok(worst < .001);
