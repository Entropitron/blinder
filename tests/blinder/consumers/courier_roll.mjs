// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Measure actual skinned shoe vertices, not the marker below the ankle.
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
const components = scene.userData.blinder_runtime.components;
const motion = components['game:locomotion'].Walk;
const roll = components['game:motion'].roll;
const travel = new Vector3(...motion.translation_m_yup);
assert.deepEqual(motion.stance_phase, {L: [0, .5], R: [.5, 1]});
assert.ok(travel.distanceTo(new Vector3(0, 0, -.44)) < 1e-6);
assert.deepEqual(roll.wave_flat_frames, [31, 43]);
assert.deepEqual(roll.flat_stance_fraction, [3 / 12, 8 / 12]);
const hz = 96;

function shoes(side) {
  const rows = [];
  const scratch = new Vector3();
  scene.traverse(mesh => {
    if (!mesh.isSkinnedMesh) return;
    const {bones, boneInverses} = mesh.skeleton;
    const ankle = bones.findIndex(bone => bone.name === `Ankle_${side}`);
    if (ankle < 0) return;
    const {position, skinWeight, skinIndex} = mesh.geometry.attributes;
    for (let i = 0; i < position.count; i++) {
      const name = bones[skinIndex.getX(i)].name;
      if (name !== `Ankle_${side}` && name !== `Ball_${side}`) continue;
      assert.equal(skinWeight.getX(i), 1);
      // The initial scene is already pitched. Identify endpoints in ankle bind space.
      scratch.fromBufferAttribute(position, i).applyMatrix4(mesh.bindMatrix).applyMatrix4(boneInverses[ankle]);
      rows.push({mesh, i, y: scratch.y, z: scratch.z, point: new Vector3()});
    }
  });
  const floor = Math.min(...rows.map(row => row.y));
  const sole = rows.filter(row => row.y <= floor + 1e-6);
  const heel = Math.max(...sole.map(row => row.z));
  const toe = Math.min(...sole.map(row => row.z));
  assert.ok(heel - toe > .15);
  for (const [end, z] of [['heel', heel], ['toe', toe]]) {
    const pivot = new Vector3(...roll[`${end}_ankle_local_m_yup`]);
    assert.ok(pivot.distanceTo(new Vector3(0, floor, z)) < 1e-6);
  }
  return {rows, heel: sole.filter(row => Math.abs(row.z - heel) < 1e-6),
    toe: sole.filter(row => Math.abs(row.z - toe) < 1e-6)};
}

const feet = {L: shoes('L'), R: shoes('R')};
let seam = 0;
for (const name of ['Walk', 'Wave']) {
  let slip = 0, penetration = 0;
  const clip = animations.find(item => item.name === name);
  assert.ok(Math.abs(clip.duration - 1) < 1e-6);
  const mixer = new AnimationMixer(scene);
  const action = mixer.clipAction(clip).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  const walk = name === 'Walk';
  for (let i = 0; i <= hz; i++) {
    const t = i / hz;
    mixer.setTime(t);
    scene.updateMatrixWorld(true);
    for (const [side, foot] of Object.entries(feet)) {
      for (const row of foot.rows) {
        const {mesh, point} = row;
        mesh.getVertexPosition(row.i, point).applyMatrix4(mesh.matrixWorld);
        penetration = Math.max(penetration, -point.y);
        if (i === 0 && walk) row.initial = point.clone();
        if (i === 0 || i === hz) seam = Math.max(seam, point.distanceTo(row.initial));
        if (walk) point.addScaledVector(travel, t);
        if (i === 0) row.anchor = null;
      }
      const [start, end] = motion.stance_phase[side];
      if (walk && (t < start || t > end)) {
        if (t === (side === 'L' ? .75 : .25)) assert.ok(foot.rows.every(row => row.point.y > .05));
        continue;
      }
      const u = (t - start) / (end - start);
      const flat = walk ? u >= 3 / 12 && u <= 8 / 12 : t >= .25 && t <= .75;
      const heel = walk ? u < .5 : side === 'L';
      const planted = flat ? foot.heel.concat(foot.toe) : heel ? foot.heel : foot.toe;
      for (const row of planted) {
        // Keep the anchor through changes of contact mode, including Wave's return.
        row.anchor ??= row.point.clone();
        assert.ok(Math.abs(row.point.y) < .0004);
        slip = Math.max(slip, Math.hypot(row.point.x - row.anchor.x, row.point.z - row.anchor.z));
      }
      if (walk ? u === 0 || u === 1 : i === 0 || i === hz) {
        assert.ok((heel ? foot.toe : foot.heel).every(row => row.point.y > .03));
      }
    }
  }
  mixer.stopAllAction();
  console.log(`Three.js ${name} shoes at 96 Hz (mm)`,
    {slip: slip * 1000, penetration: penetration * 1000, seam: seam * 1000});
  assert.ok(slip < .0001 && penetration < .0004 && seam < 1e-6);
}
