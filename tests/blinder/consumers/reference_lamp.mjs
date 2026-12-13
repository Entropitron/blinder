// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {AnimationMixer, Box3, LoopOnce, Quaternion, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const data = await readFile(process.argv[2]);
const {issues} = await validateBytes(data);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
const painted = await readFile(process.argv[3]);
const checked = await validateBytes(painted);
assert.equal(checked.issues.numErrors, 0, JSON.stringify(checked.issues.messages));
const end = 20 + painted.readUInt32LE(12);
const doc = JSON.parse(painted.subarray(20, end));
const shade = doc.nodes.find(n => n.name === 'Shade');
const primitive = doc.meshes[shade.mesh].primitives[0];
assert.ok(Number.isInteger(primitive.attributes.TEXCOORD_0));
const {baseColorTexture} = doc.materials[primitive.material].pbrMetallicRoughness;
const image = doc.images[doc.textures[baseColorTexture.index].source];
const view = doc.bufferViews[image.bufferView];
const offset = end + 8 + (view.byteOffset ?? 0);
assert.deepEqual(painted.subarray(offset, offset + view.byteLength), await readFile(process.argv[4]));
const {scene, animations} = await new GLTFLoader().parseAsync(
  data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength), ''
);
assert.equal(animations.length, 1);
const hinge = scene.getObjectByName('Hinge');
const socket = scene.getObjectByName('BulbSocket');
assert.equal(socket.parent, hinge);
assert.equal(socket.userData.blinder_runtime.id, 'lamp.socket');
const collider = scene.getObjectByName('Base').userData.blinder_runtime.components['game:collider'];
assert.ok(Math.abs(collider.radius_m - .105) < .001 && Math.abs(collider.height_m - .028) < .001);
const mixer = new AnimationMixer(scene);
const action = mixer.clipAction(animations[0]);
action.setLoop(LoopOnce, 1);
action.clampWhenFinished = true;
action.play();
const axis = new Vector3(0, 0, -1);
const pivot = new Vector3(0, .352, 0);
let drift = 0;
for (let frame = 0; frame <= 24; ++frame) {
  mixer.setTime(frame / 24);
  const angle = frame / 24 * Math.PI / 3;
  const expected = new Vector3(.084, .136/3, 0).applyAxisAngle(axis, angle).add(pivot);
  assert.ok(hinge.getWorldPosition(new Vector3()).distanceTo(pivot) < .001);
  const rotation = hinge.getWorldQuaternion(new Quaternion()).normalize();
  assert.ok(rotation.angleTo(new Quaternion().setFromAxisAngle(axis, angle)) < Math.PI / 360);
  drift = Math.max(drift, socket.getWorldPosition(new Vector3()).distanceTo(expected));
  if (!frame) {
    const bounds = new Box3().setFromObject(scene, true);
    assert.ok(Math.abs(bounds.max.y - bounds.min.y - .42) < .001);
  }
}
console.log('Recovered GLB maximum socket error (mm):', drift * 1000);
assert.ok(drift < .001);
