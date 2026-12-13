// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {AnimationMixer, ClampToEdgeWrapping, LoopOnce, MeshBasicMaterial, MeshStandardMaterial, NearestFilter, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

// Node has no ImageBitmap. Check PNG dimensions here; Godot checks decoded colors.
globalThis.self = globalThis;
globalThis.createImageBitmap = async blob => {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  assert.equal(String.fromCharCode(...bytes.subarray(1, 4)), 'PNG');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {width: view.getUint32(16), height: view.getUint32(20), close() {}};
};

async function load(path) {
  const bytes = await readFile(path);
  const {issues, info} = await validateBytes(bytes);
  assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages));
  assert.equal(issues.truncated, false);
  assert.deepEqual(issues.messages.filter(item => item.code === 'UNSUPPORTED_EXTENSION'), []);
  const gltf = await new GLTFLoader().parseAsync(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
  return {gltf, info, issues};
}

function meshesOf(scene) {
  const meshes = [];
  scene.traverse(mesh => { if (mesh.isMesh) meshes.push(mesh); });
  return meshes;
}

function play(asset, name) {
  const mixer = new AnimationMixer(asset.scene);
  const action = mixer.clipAction(asset.animations.find(clip => clip.name === name));
  action.clampWhenFinished = true;
  action.setLoop(LoopOnce, 1);
  action.play();
  return mixer;
}

const scratch = new Vector3();
function expectMorph(eyes, name, tick) {
  const peak = name === 'Walk' ? 9 : 5;
  const blink = Math.max(0, Math.min(1 + tick - peak, 1 - (tick - peak) / 2));
  const glance = name === 'Walk' ? 0 : Math.min(tick / 6, 1, (24 - tick) / 6);
  const [b, g] = eyes.morphTargetInfluences;
  assert.ok(Math.abs(b - blink) < 1e-5 && Math.abs(g - glance) < 1e-5, `${name} ${tick}`);
  const position = eyes.geometry.attributes.position;
  for (let j = 0; j < position.count; j++) {
    const point = eyes.getVertexPosition(j, scratch);
    assert.ok(Math.abs(point.x - position.getX(j) + .009 * glance) < 1e-6);
    assert.ok(Math.abs(point.y - position.getY(j) * (1 - .89 * blink)) < 1e-6);
  }
}

const base = await load(process.argv[2]);
const styled = await load(process.argv[3]);
const finding = message => `${message.severity}|${message.code}|${message.pointer}`;
const baseFindings = new Set(base.issues.messages.map(finding));
const added = styled.issues.messages.filter(message => !baseFindings.has(finding(message)));
assert.deepEqual(added, [], `styled validator ${JSON.stringify(added)}`);
const noted = [...new Set(base.issues.messages.map(message => message.code))].join(',');
assert.ok(!(base.info.extensionsUsed || []).includes('KHR_materials_unlit'));
assert.ok(styled.info.extensionsUsed.includes('KHR_materials_unlit'));

const pairs = [];
const baseMeshes = meshesOf(base.gltf.scene);
const styledMeshes = meshesOf(styled.gltf.scene);
assert.equal(baseMeshes.length, 8);
assert.equal(styledMeshes.length, 8);
for (const meshes of [baseMeshes, styledMeshes]) {
  const skinned = meshes.filter(mesh => mesh.isSkinnedMesh);
  assert.equal(skinned.length, 7);
  for (const mesh of skinned) assert.equal(mesh.skeleton.bones.length, 32);
}
for (const [mesh, ref] of styledMeshes.map((mesh, i) => [mesh, baseMeshes[i]])) {
  assert.equal(mesh.name, ref.name);
  assert.equal(mesh.geometry.attributes.position.count, ref.geometry.attributes.position.count);
  assert.equal(mesh.material.name, ref.material.name);
  pairs.push([mesh, ref]);
}
const names = [...new Set(baseMeshes.map(mesh => mesh.material.name))];
assert.equal(names.length, 7);

for (const mesh of baseMeshes) {
  assert.ok(mesh.material instanceof MeshStandardMaterial);
  assert.equal(mesh.material.map, null);
  assert.equal(mesh.geometry.attributes.uv1, undefined);
}
for (const mesh of styledMeshes) {
  const {material} = mesh;
  assert.ok(material instanceof MeshBasicMaterial);
  const {map} = material;
  assert.equal(map.image.height, 1);
  assert.equal(map.image.width, 4);
  assert.equal(map.channel, 1);
  assert.equal(map.magFilter, NearestFilter);
  assert.equal(map.minFilter, NearestFilter);
  assert.equal(map.wrapS, ClampToEdgeWrapping);
  assert.equal(map.wrapT, ClampToEdgeWrapping);
  const uv = mesh.geometry.attributes.uv1;
  let low = Infinity, high = -Infinity;
  for (let i = 0; i < uv.count; i++) {
    const u = uv.getX(i);
    assert.ok(Number.isFinite(u));
    assert.ok(Math.abs(uv.getY(i) - .5) < 1e-5);
    low = Math.min(low, u);
    high = Math.max(high, u);
  }
  assert.ok(high - low > .5);
}

for (const asset of [base.gltf, styled.gltf]) {
  assert.deepEqual(asset.animations.map(clip => clip.name), ['Walk', 'Wave']);
  for (const clip of asset.animations) assert.equal(clip.duration, 1);
  const eyes = asset.scene.getObjectByName('Eyes');
  assert.deepEqual(eyes.morphTargetDictionary, {Blink: 0, Glance: 1});
  assert.equal(eyes.parent.name, 'Head');
}

const point = new Vector3();
const reference = new Vector3();
let skinError = 0;
for (const name of ['Walk', 'Wave']) {
  const original = play(base.gltf, name);
  const remix = play(styled.gltf, name);
  for (let i = 0; i <= 48; i++) {
    const phase = i / 48;
    original.setTime(phase);
    remix.setTime(phase);
    base.gltf.scene.updateMatrixWorld(true);
    styled.gltf.scene.updateMatrixWorld(true);
    for (const [mesh, ref] of pairs) {
      for (let j = 0; j < mesh.geometry.attributes.position.count; j++) {
        mesh.getVertexPosition(j, point).applyMatrix4(mesh.matrixWorld);
        ref.getVertexPosition(j, reference).applyMatrix4(ref.matrixWorld);
        const delta = point.distanceTo(reference);
        if (mesh.isSkinnedMesh) skinError = Math.max(skinError, delta);
        else assert.ok(delta < 1e-4, `${mesh.name} ${delta}`);
      }
    }
    const tick = i / 2;
    expectMorph(base.gltf.scene.getObjectByName('Eyes'), name, tick);
    expectMorph(styled.gltf.scene.getObjectByName('Eyes'), name, tick);
  }
  original.stopAllAction();
  remix.stopAllAction();
}
assert.ok(skinError < 1e-4, `skin ${skinError}`);
console.log(`courier style ok materials=7 primitives=8 skin_max_m=${skinError} morphs=Blink,Glance validator_errors=0 validator_warnings=0 validator_info=${noted || 'none'}`);
