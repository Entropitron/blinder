// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// node usd_morph.mjs path.glb expected.json
// Self-contained glTF: one mesh, one LINEAR morph-weight clip, POSITION and
// NORMAL targets, optional embedded PNGs. Khronos first, then Three.js
// GLTFLoader and AnimationMixer (LoopOnce, clamp at the exact end).

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {AnimationMixer, InterpolateLinear, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

globalThis.self = globalThis;
globalThis.ProgressEvent ??= class extends Event {};

// Node has no ImageBitmap. Dimensions are enough for GLTFLoader to accept the texture.
globalThis.createImageBitmap = async blob => {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  assert.equal(String.fromCharCode(...bytes.subarray(1, 4)), 'PNG');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {width: view.getUint32(16), height: view.getUint32(20), close() {}};
};

const glbPath = process.argv[2];
const expectedPath = process.argv[3];
assert.ok(glbPath && expectedPath, 'usage: node usd_morph.mjs path.glb expected.json');

const bytes = await readFile(glbPath);
const expected = JSON.parse(await readFile(expectedPath, 'utf8'));
assert.ok(Array.isArray(expected.samples) && expected.samples.length > 0, 'samples');
assert.equal(typeof expected.max_error_m, 'number');
assert.equal(typeof expected.max_normal_degrees, 'number');
assert.equal(typeof expected.targets, 'number');

const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
assert.equal(issues.numWarnings, 0, JSON.stringify(issues.messages));

const gltf = await new GLTFLoader().parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const meshes = [];
gltf.scene.traverse(obj => { if (obj.isMesh) meshes.push(obj); });
assert.equal(meshes.length, 1, `meshes ${meshes.length}`);
const mesh = meshes[0];
assert.equal(gltf.animations.length, 1, `animations ${gltf.animations.length}`);
const clip = gltf.animations[0];
const weightTracks = clip.tracks.filter(track => track.name.endsWith('.morphTargetInfluences'));
assert.equal(weightTracks.length, 1, weightTracks.map(track => track.name).join(','));
assert.equal(clip.tracks.length, 1, `tracks ${clip.tracks.map(track => track.name).join(',')}`);
const track = weightTracks[0];
assert.equal(track.getInterpolation(), InterpolateLinear);
assert.equal(track.getValueSize(), expected.targets);

const geometry = mesh.geometry;
const positionTargets = geometry.morphAttributes.position ?? [];
const normalTargets = geometry.morphAttributes.normal ?? [];
assert.equal(positionTargets.length, expected.targets, 'POSITION targets');
assert.equal(normalTargets.length, expected.targets, 'NORMAL targets');
assert.equal(mesh.morphTargetInfluences.length, expected.targets);
assert.equal(geometry.morphTargetsRelative, true);
const vertexCount = geometry.attributes.position.count;
assert.equal(geometry.attributes.normal.count, vertexCount);
for (const sample of expected.samples) {
  assert.equal(sample.positions.length, vertexCount, `positions @ ${sample.seconds}`);
  assert.equal(sample.normals.length, vertexCount, `normals @ ${sample.seconds}`);
}

const endSample = expected.samples.at(-1);
assert.ok(Math.abs(endSample.seconds - clip.duration) <= 1e-5, `wrong clip end ${clip.duration}`);

const mixer = new AnimationMixer(gltf.scene);
const action = mixer.clipAction(clip).setLoop(LoopOnce, 1);
action.clampWhenFinished = true;
action.play();

const point = new Vector3();
const normal = new Vector3();
const delta = new Vector3();
const reference = new Vector3();

function morphedNormal(index) {
  normal.fromBufferAttribute(geometry.attributes.normal, index);
  const influences = mesh.morphTargetInfluences;
  for (let i = 0; i < normalTargets.length; i++) {
    const influence = influences[i];
    if (!influence) continue;
    delta.fromBufferAttribute(normalTargets[i], index);
    normal.addScaledVector(delta, influence);
  }
}

function poseError(sample) {
  let maxPos = 0;
  let maxDeg = 0;
  let worstPos = 0;
  let worstNormal = 0;
  for (const influence of mesh.morphTargetInfluences) assert.ok(Number.isFinite(influence));
  for (let i = 0; i < vertexCount; i++) {
    mesh.getVertexPosition(i, point);
    const [x, y, z] = sample.positions[i];
    const positionError = Math.hypot(point.x - x, point.y - y, point.z - z);
    assert.ok(Number.isFinite(positionError));
    if (positionError > maxPos) { maxPos = positionError; worstPos = i; }
    morphedNormal(i);
    const [nx, ny, nz] = sample.normals[i];
    reference.set(nx, ny, nz);
    const left = normal.length();
    const right = reference.length();
    assert.ok(left > 1e-12 && right > 1e-12);
    const degrees = normal.angleTo(reference) * 180 / Math.PI;
    assert.ok(Number.isFinite(degrees));
    if (degrees > maxDeg) { maxDeg = degrees; worstNormal = i; }
  }
  return {maxPos, maxDeg, worstPos, worstNormal};
}

let maxError = 0;
let maxDegrees = 0;
function check(sample, seconds = sample.seconds) {
  action.paused = false;
  mixer.setTime(seconds);
  if (seconds >= clip.duration) assert.ok(action.paused && action.time === clip.duration);
  const {maxPos, maxDeg, worstPos, worstNormal} = poseError(sample);
  maxError = Math.max(maxError, maxPos);
  maxDegrees = Math.max(maxDegrees, maxDeg);
  assert.ok(maxPos <= expected.max_error_m, `t=${seconds} vertex=${worstPos} error_m=${maxPos}`);
  assert.ok(maxDeg <= expected.max_normal_degrees, `t=${seconds} normal=${worstNormal} degrees=${maxDeg}`);
}

check(endSample, clip.duration);
for (const sample of [...expected.samples].reverse()) check(sample);
action.stop().play();
for (const sample of expected.samples) check(sample);
check(endSample, clip.duration + 1);
console.log({samples: expected.samples.length, vertexCount, targets: expected.targets, maxError, maxDegrees,
  validatorWarnings: issues.numWarnings});
