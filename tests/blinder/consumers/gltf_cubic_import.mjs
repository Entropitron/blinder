// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {validateBytes} from 'gltf-validator';
import {MeshoptDecoder} from 'meshoptimizer';
import {AnimationMixer, LoopOnce, Vector3} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';

const bytes = await readFile(process.argv[2]);
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages));
assert.ok(!issues.truncated);
await MeshoptDecoder.ready;
const {scene, animations, parser} = await new GLTFLoader().setMeshoptDecoder(MeshoptDecoder).parseAsync(
  bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), '');
const compressed = parser.json.extensionsRequired?.includes('EXT_meshopt_compression');
// The pinned validator cannot inspect compressed contents. Exercise the decoded data below.
assert.deepEqual(issues.messages.filter(m => m.code === 'UNSUPPORTED_EXTENSION').map(m => m.pointer),
                 compressed ? ['/extensionsUsed/' + parser.json.extensionsUsed.indexOf('EXT_meshopt_compression')] : []);
const mixer = new AnimationMixer(scene);
const action = mixer.clipAction(animations[0]).setLoop(LoopOnce, 1);
action.clampWhenFinished = true;
action.play();
const samples = JSON.parse(await readFile(process.argv[3], 'utf8'));
let peak = 0;
assert.equal(scene.getObjectByName('Flag').skeleton.bones.length, 1);
for (const {seconds, Shape, Rail, Flag} of samples) {
  mixer.setTime(seconds);
  scene.updateMatrixWorld(true);
  for (const [name, reference] of Object.entries({Shape, Rail, Flag})) {
    const mesh = scene.getObjectByName(name);
    assert.equal(mesh.geometry.attributes.position.count, reference.length);
    for (const [i, [x, y, z]] of reference.entries()) {
      const point = mesh.getVertexPosition(i, new Vector3()).applyMatrix4(mesh.matrixWorld);
      // Expected coordinates are in the Z-up scene.
      const error = Math.hypot(point.x - x, -point.z - y, point.y - z);
      assert.ok(error < (compressed && name === 'Flag' ? .0004 : 1e-5), `${name} at ${seconds}s: ${error} m`);
      peak = Math.max(peak, error);
    }
  }
}
console.log(`Three.js: ${samples.length} cubic morph, TRS and skin poses, peak ${peak} m`);
