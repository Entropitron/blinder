// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {AnimationMixer, Box3, LoadingManager, LoopOnce, Matrix4, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

globalThis.ProgressEvent ??= class { constructor(type, args) { Object.assign(this, {type}, args); } };
const root = process.argv[2];
const bin = await readFile(join(root, 'mesh data.bin'));
const manager = new LoadingManager();
manager.setURLModifier(url => url === 'mesh%20data.bin' ? `data:application/octet-stream;base64,${bin.toString('base64')}` : url);
for (const name of ['sample.glb', 'external.gltf', 'inline.gltf']) {
  const bytes = await readFile(join(root, 'dense-' + name));
  for (const payload of [await readFile(join(root, name)), bytes]) {
    const {issues} = await validateBytes(payload, {
      uri: name, externalResourceFunction: uri => readFile(join(root, decodeURIComponent(uri))),
    });
    assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
  }
  const {scene, scenes, cameras, animations} = await new GLTFLoader(manager).parseAsync(
    bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
  assert.equal(scenes.length, 2);
  assert.equal(cameras[0].far, 20);
  assert.deepEqual(scene.children[3].position.toArray(), [3, 2, 1]);
  assert.equal(scene.children[4].material.roughness, .375);
  assert.deepEqual(scene.children.map(o => o.type),
    ['Points', 'LineSegments', 'LineLoop', 'Line', 'Mesh', 'Mesh', 'Mesh']);
  for (const obj of scene.children) {
    const {position, normal, uv, color} = obj.geometry.attributes;
    assert.equal(position.count, 6);
    assert.equal(position.getZ(2), 2);
    assert.equal(position.getX(3), 1);
    assert.equal(normal.getZ(2), 1);
    assert.equal(uv.getY(3), 1);
    assert.ok(Math.abs(color.getZ(4) - .6) < 1e-6);
  }
  const mixer = new AnimationMixer(scene);
  const action = mixer.clipAction(animations[0]).setLoop(LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();
  for (let i = 0; i <= 16; ++i) {
    const t = i / 16;
    mixer.setTime(t);
    assert.equal(scene.children[0].position.x, 2 * t);
    assert.equal(scene.children[1].scale.z, t === 1 ? 3 : 1);
    assert.equal(scene.children[2].position.y, 2 * t * t * (3 - 2 * t));
  }
  console.log(`${name}: Khronos, 7 modes, 2 scenes, 17 poses OK`);
}

const field = await readFile(join(root, 'field.glb'));
const {issues} = await validateBytes(field);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
const {scene} = await new GLTFLoader().parseAsync(
  field.buffer.slice(field.byteOffset, field.byteOffset + field.byteLength), '');
const leaf = scene.getObjectByName('Leaf');
assert.ok(leaf.isInstancedMesh);
assert.equal(leaf.count, 4097);
assert.equal(leaf.userData.blinder_instances.ids[4096], 'edge');
const box = new Box3().setFromObject(scene);
assert.ok(box.min.distanceTo(new Vector3(5, 1, -3)) < .0001);
assert.ok(box.max.distanceTo(new Vector3(107, 7, 87)) < .0001);
const instance = new Matrix4();
leaf.getMatrixAt(4096, instance);
for (const [i, world] of [[95, 1, 87], [95, 7, 85], [107, 4, 87]].entries()) {
  const point = leaf.getVertexPosition(i, new Vector3()).applyMatrix4(instance).applyMatrix4(leaf.matrixWorld);
  assert.ok(point.distanceTo(new Vector3(...world)) < .00001);
}
console.log('Three.js: 4097 instances, runtime IDs and transformed bounds OK');
