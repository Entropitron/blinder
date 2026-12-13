// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// node van.mjs asset.glb
// In-place Roll. The axle is local +X, glTF Y is up, and one negative turn
// matches game:locomotion.Roll over the 0.30 m tire. Tire vertices sit on the
// RigidBatch skin and are addressed by bone name, not by walking the pivot.

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {AnimationMixer, LoopOnce, Quaternion, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const RADIUS = .30;
const HZ = 96;
const GAP = .002; // 32-gon sagitta at this radius is about 1.4 mm.
const RADIAL = 1e-4;
const SLIP = 1e-3;
const WHEELS = ['Wheel_FL', 'Wheel_FR', 'Wheel_RL', 'Wheel_RR'];
const point = new Vector3();
const hub = new Vector3();
const axle = new Vector3();
const quat = new Quaternion();
const rel = new Quaternion();
const spin = angle => Math.atan2(Math.sin(angle), Math.cos(angle));

const bytes = await readFile(process.argv[2]);
const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
const asset = JSON.parse(new TextDecoder().decode(bytes.subarray(20, 20 + view.getUint32(12, true)))).asset;
assert.ok(String(asset.version).startsWith('2'), asset.version);
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages.filter(item => item.severity < 2)));
const gltf = await new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const travel = gltf.scene.userData.blinder_runtime.components['game:locomotion'].Roll.translation_m_yup;
assert.ok(new Vector3(...travel).distanceTo(new Vector3(0, 0, -2 * Math.PI * RADIUS)) < 1e-9);
const clip = gltf.animations.find(item => item.name === 'Roll');
assert.ok(clip && Math.abs(clip.duration - 1) < 1e-6, clip?.duration);

function place(mesh, index) {
  return mesh.getVertexPosition(index, point).applyMatrix4(mesh.matrixWorld);
}

const meshes = [];
gltf.scene.traverse(obj => { if (obj.isSkinnedMesh) meshes.push(obj); });
assert.ok(meshes.length);

function vertices(name) {
  const rows = [];
  for (const mesh of meshes) {
    const id = mesh.skeleton.bones.findIndex(bone => bone.name === name);
    if (id < 0) continue;
    const index = mesh.geometry.attributes.skinIndex;
    const weight = mesh.geometry.attributes.skinWeight;
    for (let i = 0; i < weight.count; i++) {
      for (let slot = 0; slot < 4; slot++) {
        if (index.getComponent(i, slot) !== id || weight.getComponent(i, slot) === 0) continue;
        assert.equal(weight.getComponent(i, slot), 1, name);
        rows.push([mesh, i]);
        break;
      }
    }
  }
  assert.ok(rows.length, name);
  return rows;
}

gltf.scene.updateMatrixWorld(true);
const wheels = WHEELS.map(name => {
  const node = gltf.scene.getObjectByName(name);
  assert.ok(node, name);
  const verts = vertices(name);
  node.getWorldPosition(hub);
  node.getWorldQuaternion(quat);
  axle.set(1, 0, 0).transformDirection(node.matrixWorld);
  assert.ok(axle.distanceTo(new Vector3(1, 0, 0)) < 1e-3, name);
  let low = Infinity, radial = 0;
  for (const [mesh, index] of verts) {
    place(mesh, index);
    low = Math.min(low, point.y);
    const offset = point.sub(hub);
    const along = offset.dot(axle);
    radial = Math.max(radial, Math.sqrt(Math.max(0, offset.lengthSq() - along * along)));
  }
  assert.ok(Math.abs(radial - RADIUS) < RADIAL, `${name} ${radial}`);
  assert.ok(hub.y - low > RADIUS * .5, name);
  return {name, node, verts, hub: hub.clone(), q: quat.clone(), radial};
});
const at = Object.fromEntries(wheels.map(wheel => [wheel.name, wheel]));
const track = at.Wheel_FR.hub.x - at.Wheel_FL.hub.x;
const wheelbase = Math.abs(at.Wheel_FL.hub.z - at.Wheel_RL.hub.z);
for (const [left, right] of [['Wheel_FL', 'Wheel_FR'], ['Wheel_RL', 'Wheel_RR']]) {
  assert.ok(at[left].hub.x < 0 && at[right].hub.x > 0);
  assert.ok(Math.abs(at[left].hub.x + at[right].hub.x) < 1e-3);
  assert.ok(Math.abs(at[left].hub.z - at[right].hub.z) < 1e-3);
  assert.ok(Math.abs(at[left].hub.y - RADIUS) < 1e-3 && Math.abs(at[right].hub.y - at[left].hub.y) < 1e-3);
}
assert.ok(Math.abs(at.Wheel_FL.hub.x - at.Wheel_RL.hub.x) < 1e-3);
assert.ok(Math.abs(at.Wheel_FR.hub.x - at.Wheel_RR.hub.x) < 1e-3);
assert.ok(Math.abs(Math.abs(at.Wheel_FR.hub.z - at.Wheel_RR.hub.z) - wheelbase) < 1e-3);
assert.ok(track > .2 && wheelbase > .2);

// Check the rocker corners and arch vertices within the tire's axial span.
// This catches a panel that clips the tread despite correct spin and ground contact.
for (const [mesh, index] of vertices('Coach')) {
  place(mesh, index);
  for (const wheel of wheels) {
    if (Math.abs(point.x - wheel.hub.x) > .08) continue;
    const gap = Math.hypot(point.y - wheel.hub.y, point.z - wheel.hub.z) - RADIUS;
    assert.ok(gap >= .004, `${wheel.name} body vertex clearance ${gap} m`);
  }
}

const mixer = new AnimationMixer(gltf.scene);
const action = mixer.clipAction(clip).setLoop(LoopOnce, 1);
action.clampWhenFinished = true;
action.play();
let turned = 0, prev = 0, lift = -Infinity, planted = Infinity, slip = 0;
for (let frame = 0; frame <= HZ; frame++) {
  mixer.setTime(frame / HZ);
  gltf.scene.updateMatrixWorld(true);
  let shared = 0;
  for (const [index, wheel] of wheels.entries()) {
    wheel.node.getWorldQuaternion(quat);
    rel.copy(wheel.q).invert().multiply(quat);
    assert.ok(Math.hypot(rel.y, rel.z) < 1e-3, wheel.name);
    const angle = 2 * Math.atan2(rel.x, rel.w);
    if (!index) shared = angle;
    else assert.ok(Math.abs(spin(angle - shared)) < 1e-3, wheel.name);
    axle.set(1, 0, 0).transformDirection(wheel.node.matrixWorld);
    wheel.node.getWorldPosition(hub);
    assert.ok(axle.distanceTo(new Vector3(1, 0, 0)) < 1e-3 && hub.distanceTo(wheel.hub) < 1e-4, wheel.name);
    let low = Infinity;
    for (const [mesh, vertex] of wheel.verts) low = Math.min(low, place(mesh, vertex).y);
    lift = Math.max(lift, low);
    planted = Math.min(planted, low);
  }
  const step = frame ? spin(shared - prev) : 0;
  prev = shared;
  turned += step;
  if (frame) slip = Math.max(slip, Math.abs(step * RADIUS * HZ - travel[2]));
}
assert.ok(Math.abs(turned + 2 * Math.PI) < 1e-2, turned);
assert.ok(slip < SLIP, slip);
assert.ok(planted > -1e-4 && planted < 1e-3 && lift < GAP, `planted ${planted} lift ${lift}`);
const info = [...new Set(issues.messages.map(item => item.code))].join(',') || 'none';
const radius = Math.max(...wheels.map(wheel => wheel.radial));
console.log(`van ok radius_m=${radius.toFixed(4)} gap_m=${lift.toExponential(2)} planted_m=${planted.toExponential(2)} track_m=${track.toFixed(4)} wheelbase_m=${wheelbase.toFixed(4)} turn_rad=${turned.toFixed(5)} slip_m_s=${slip.toExponential(2)} validator_info=${info}`);
