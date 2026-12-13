// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Check the subset selected by Babylon's vertex attribute path, not just
// the imported animation tracks. NullEngine does not execute shaders.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {ImportMeshAsync, NullEngine, Scene, Vector3, VertexBuffer} from '@babylonjs/core';
import '@babylonjs/loaders/glTF/index.js';

const [glb, reference] = process.argv.slice(2);
const expected = JSON.parse(await readFile(reference, 'utf8'));
const engine = new NullEngine();
const scene = new Scene(engine);
scene.useRightHandedSystem = true;
const {meshes, animationGroups} = await ImportMeshAsync(
  new Uint8Array(await readFile(glb)), scene, {pluginExtension: '.glb'});
const mesh = meshes.find(item => item.morphTargetManager);
const manager = mesh.morphTargetManager;
assert.equal(manager.numTargets, expected.targets);
assert.equal(manager.isUsingTextureForTargets, false);
assert.equal(animationGroups.length, 1);
const [clip] = animationGroups;
const fps = clip.targetedAnimations[0].animation.framePerSecond;
assert.ok(Math.abs(clip.to / fps - expected.samples.at(-1).seconds) < 1e-6);
clip.stop();
clip.start(false);
clip.pause();

const base = mesh.getVerticesData(VertexBuffer.PositionKind);
const normals = mesh.getVerticesData(VertexBuffer.NormalKind);
const targets = Array.from({length: manager.numTargets}, (_, i) => manager.getTarget(i));
let maxError = 0, maxDegrees = 0, maxActive = 0;
for (const {seconds, positions, normals: referenceNormals} of expected.samples) {
  clip.goToFrame(seconds * fps);
  assert.equal(base.length, 3 * positions.length);
  const active = Array.from({length: manager.numInfluencers}, (_, i) => manager.getActiveTarget(i));
  maxActive = Math.max(maxActive, active.length);
  for (const target of targets) {
    assert.ok(target.influence === 0 || active.includes(target), `discarded ${target.name} at ${seconds}s`);
  }
  // Babylon stores absolute target attributes. Use the float weights
  // exposed to the material in the same order as the active targets.
  const p = Float64Array.from(base);
  const n = Float64Array.from(normals);
  for (const [i, target] of active.entries()) {
    const weight = manager.influences[i];
    assert.equal(weight, Math.fround(target.influence));
    const dp = target.getPositions(), dn = target.getNormals();
    for (let j = 0; j < p.length; j++) {
      p[j] += weight * (dp[j] - base[j]);
      n[j] += weight * (dn[j] - normals[j]);
    }
  }
  for (let v = 0; v < positions.length; v++) {
    const pos = Vector3.FromArray(p, 3 * v);
    maxError = Math.max(maxError, Vector3.Distance(pos, Vector3.FromArray(positions[v])));
    const normal = Vector3.FromArray(n, 3 * v);
    assert.ok(normal.length() > 0);
    const cosine = Vector3.Dot(normal.normalize(), Vector3.FromArray(referenceNormals[v]).normalize());
    maxDegrees = Math.max(maxDegrees, Math.acos(Math.max(-1, Math.min(1, cosine))) * 180 / Math.PI);
  }
}
console.log({samples: expected.samples.length, maxActive, maxError, maxDegrees});
assert.ok(maxError <= expected.max_error_m);
assert.ok(maxDegrees <= expected.max_normal_degrees);
scene.dispose();
engine.dispose();
