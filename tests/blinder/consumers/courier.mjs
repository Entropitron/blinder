// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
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
// Key reduction retains topology; a geometry tier only retains the rig.
const tier = process.argv[3] === '--tier';
const retargeted = !tier && !!process.argv[3];
const source = process.argv[4] && await load(process.argv[4]);
const dense = !tier && source;
const surfaceAt = process.argv.indexOf('--surface');
const surfacePath = surfaceAt >= 0 ? process.argv[surfaceAt + 1] : '';
if (surfacePath)
  assert.ok(tier && !surfacePath.startsWith('--'), '--surface requires --tier and a path');
// Eight posed frames: Walk rest, swing, blink, opposite swing; Wave rest, blink, glance, half-glance.
const SURFACE = {Walk: new Set([0, 12, 18, 36]), Wave: new Set([0, 10, 24, 42])};
const markers = ['Pelvis', 'Chest', 'Head', 'Eyes', 'Wrist_L', 'Wrist_R', 'Parcel', 'SocketGrip',
  'SocketHat', 'SocketTag', 'Ankle_L', 'Ankle_R', 'Ball_L', 'Ball_R', 'Contact_L', 'Contact_R', 'Bag'];
if (tier) {
  for (const asset of [source, {scene, animations}]) {
    assert.deepEqual(asset.animations.map(c => c.name), ['Walk', 'Wave']);
    assert.equal(asset.scene.getObjectByName('SocketGrip').parent.name, 'Parcel');
    assert.equal(asset.scene.getObjectByName('SocketTag').parent.name, 'Bag');
    for (const name of markers) assert.ok(asset.scene.getObjectByName(name), name);
  }
}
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
const stride = retargeted ? Number(process.argv[3]) : .44;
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
      const length = joint.name.startsWith('Ankle') ? (retargeted ? .315 : .34) : (retargeted ? .295 : .36);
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

let worst = 0, surfaceError = 0, compared = 0, markerError = 0, poses = 0;
const surface = {frames: [], high: {points: {}}, low: {points: {}}};
let sawBlink = false, sawGlance = false;

function storeSurface(slot, root, key) {
  const probe = new Vector3();
  const points = [];
  const first = !slot.faces;
  if (first) slot.faces = [];
  root.traverse(mesh => {
    if (!mesh.isMesh) return;
    const position = mesh.geometry.attributes.position;
    const base = points.length;
    for (let j = 0; j < position.count; j++) {
      mesh.getVertexPosition(j, probe).applyMatrix4(mesh.matrixWorld);
      points.push(probe.toArray());
    }
    if (!first) return;
    const index = mesh.geometry.index;
    const count = index ? index.count : position.count;
    const at = i => base + (index ? index.getX(i) : i);
    assert.equal(count % 3, 0);
    for (let j = 0; j < count; j += 3) slot.faces.push([at(j), at(j + 1), at(j + 2)]);
  });
  if (first) slot.count = points.length;
  assert.equal(points.length, slot.count);
  slot.points[key] = points;
}

const point = new Vector3(), reference = new Vector3();
for (const name of ['Wave', 'Walk']) {
  const mixer = play({scene, animations}, name);
  const original = source && play(source, name);
  const plants = {};
  for (let i = 0; i <= 48; i++) {
    const phase = i / 48;
    mixer.setTime(phase);
    scene.updateMatrixWorld(true);
    if (original) {
      original.setTime(phase);
      source.scene.updateMatrixWorld(true);
      if (tier) {
        for (const marker of markers) {
          source.scene.getObjectByName(marker).getWorldPosition(reference);
          scene.getObjectByName(marker).getWorldPosition(point);
          markerError = Math.max(markerError, point.distanceTo(reference));
        }
        poses += 1;
        if (surfacePath && SURFACE[name].has(i)) {
          const key = `${name}:${i}`;
          storeSurface(surface.high, source.scene, key);
          storeSurface(surface.low, scene, key);
          surface.frames.push(key);
          const [blinkNow, glanceNow] = eyes.morphTargetInfluences;
          sawBlink ||= name === 'Walk' && blinkNow > .5;
          sawGlance ||= name === 'Wave' && glanceNow > .5;
        }
      }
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
if (tier) {
  console.log('Peak tier joint and attachment change (mm)', markerError * 1000);
  assert.equal(poses, 98);
  assert.ok(markerError < .0001);
}
if (surfacePath) {
  assert.equal(surface.frames.length, 8);
  assert.ok(sawBlink && sawGlance, 'surface frames missed Blink or Glance');
  await writeFile(surfacePath, JSON.stringify(surface));
  console.log('Surface samples', surface.frames.join(' '), surfacePath);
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
