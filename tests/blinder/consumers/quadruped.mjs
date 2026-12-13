// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Replay the delivered GLB in reverse clip order. Use bind positions to
// identify points across the UV/normal splits made by the two exporters.
import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const bytes = await readFile(process.argv[2]);
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages.filter(e => e.severity < 2)));
const {scene, animations} = await new GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length), '');
const motion = scene.userData.blinder_runtime.components['game:locomotion'].Walk;
assert.deepEqual(Object.keys(motion.stance_phase).sort(), ['FL', 'FR', 'HL', 'HR']);
const stride = new Vector3().fromArray(motion.translation_m_yup);
assert.ok(stride.z < -.1 && stride.y === 0);
const vertices = [];
const faces = [];
const padsAtBind = new Set();
const index = new Map();
scene.traverse(mesh => {
  if (!mesh.isSkinnedMesh) return;
  const {position, skinIndex, skinWeight} = mesh.geometry.attributes;
  const base = vertices.length;
  assert.equal(mesh.skeleton.bones.length, 25);
  for (let i = 0; i < position.count; i++) {
    const p = new Vector3().fromBufferAttribute(position, i);
    const key = p.toArray().join(',');
    if (!index.has(key)) index.set(key, index.size);
    const joint = mesh.skeleton.bones[skinIndex.getX(i)];
    const paw = mesh.material.name === 'Pad' && /^(Ankle|Toe|Knee)_(..)$/.exec(joint.name)?.[2];
    if (mesh.material.name === 'Pad') padsAtBind.add(index.get(key));
    assert.ok(skinWeight.getX(i) > 0);
    vertices.push({mesh, i, bind: p.toArray(), id: index.get(key), paw});
  }
  const indices = mesh.geometry.index;
  for (let i = 0; i < (indices?.count ?? position.count); i += 3) {
    faces.push([0, 1, 2].map(k => vertices[base + (indices ? indices.getX(i+k) : i+k)].id));
  }
});
assert.ok(index.size > 300);
const bind = [];
for (const v of vertices) bind[v.id] = v.bind;
const samples = {};
let drift = 0, soleDrift = 0, floor = 0, lift = Infinity, wag = 0, seam = 0;
let rest;
for (const name of ['Idle', 'Walk']) {
  const clip = animations.find(a => a.name === name);
  assert.ok(Math.abs(clip.duration - 1) < 1e-6);
  const mixer = new AnimationMixer(scene);
  const action = mixer.clipAction(clip).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  const plants = {};
  for (let i = 0; i <= 48; i++) {
    const t = i / 48;
    mixer.setTime(t);
    scene.updateMatrixWorld(true);
    const points = [];
    const pads = {};
    const contacts = {};
    for (const {mesh, i: j, id, paw} of vertices) {
      const p = mesh.getVertexPosition(j, new Vector3()).applyMatrix4(mesh.matrixWorld);
      if (points[id]) assert.ok(p.distanceTo(points[id]) < 1e-6);
      points[id] = p;
      if (paw) (pads[paw] ??= []).push(p);
    }
    rest ??= points;
    for (const [j, p] of points.entries()) {
      if (i === 0 || i === 48) seam = Math.max(seam, p.distanceTo(rest[j]));
      if (name === 'Idle' && bind[j][2] > .25) wag = Math.max(wag, Math.abs(p.x - rest[j].x));
    }
    const travel = stride.clone().multiplyScalar(name === 'Walk' ? t : 0);
    for (const [paw, [start, end]] of Object.entries(motion.stance_phase)) {
      const socket = scene.getObjectByName(`Contact_${paw}`).getWorldPosition(new Vector3());
      contacts[paw] = socket.toArray();
      assert.ok(pads[paw].length >= 6);
      const bottom = Math.min(...pads[paw].map(p => p.y));
      floor = Math.min(floor, bottom);
      if (name === 'Walk' && (t < start || t > end)) {
        if (Math.abs(t - (start + end) / 2) === .5) lift = Math.min(lift, bottom);
        continue;
      }
      const world = [socket, ...pads[paw]].map(p => p.clone().add(travel));
      assert.ok(Math.abs(bottom) < .001, `Floating or buried paw ${paw}: ${bottom}`);
      plants[paw] ??= world;
      drift = Math.max(drift, Math.abs(socket.y), world[0].distanceTo(plants[paw][0]));
      for (let j = 1; j < world.length; j++) {
        soleDrift = Math.max(soleDrift, world[j].distanceTo(plants[paw][j]));
      }
    }
    if (i % 2 === 0) samples[(name === 'Idle' ? 25 : 1) + i / 2] = {
      points: points.map(p => p.toArray()), contacts,
    };
  }
  mixer.stopAllAction();
}
console.log('Three.js: metres', {drift, soleDrift, floor, lift, wag, seam}, index.size, 'bind points');
assert.ok(drift < .001 && soleDrift < .001 && floor > -.001 && lift > .012 && wag > .025 && seam < .00001);
if (process.argv[3]) await writeFile(process.argv[3], JSON.stringify({bind, faces, pads: [...padsAtBind], samples}));
