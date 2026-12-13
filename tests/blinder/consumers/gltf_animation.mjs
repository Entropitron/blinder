// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {ImportMeshAsync, NullEngine, Scene} from '@babylonjs/core';
import '@babylonjs/loaders/glTF/index.js';
import {validateBytes} from 'gltf-validator';

const bytes = new Uint8Array(await readFile(process.argv[2]));
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
assert.equal(issues.truncated, false);
assert.deepEqual(issues.messages.filter(item => item.code === 'UNSUPPORTED_EXTENSION'), []);
const engine = new NullEngine();
const scene = new Scene(engine);
scene.useRightHandedSystem = true;
const {animationGroups, meshes} = await ImportMeshAsync(bytes, scene, {pluginExtension: '.glb'});
const cubic = animationGroups.find(group => group.name === 'Cubic');
if (cubic) {
  const mesh = meshes.find(item => item.name === 'Marker');
  const camera = scene.cameras.find(item => item.name === 'Eye');
  const light = scene.lights.find(item => item.name === 'Lamp');
  assert.ok(mesh && camera && light);
  cubic.stop();
  cubic.start(false);
  cubic.pause();
  // Tangents are derivatives per second, not displacements per segment.
  const h = (u, p, q, m, n, span = 2) => (2*u**3 - 3*u*u + 1)*p + (u**3 - 2*u*u + u)*m*span
    + (-2*u**3 + 3*u*u)*q + (u**3 - u*u)*n*span;
  for (let i = 0; i <= 96; ++i) {
    const u = i / 96;
    cubic.goToFrame(cubic.to * u);
    const material = mesh.material;
    near(material.roughness, h(u, .25, .75, .125, -.125));
    near(material.metallic, h(Math.max(0, Math.min(1, 4*u-.5)), .25, .25, 6, -1, .5));
    near(material.emissiveColor.r, h(Math.min(1, 2*u), .25, .25, 5.0625, 0, 1));
    near(material.albedoColor.r, h(u, .25, .75, .25, 0));
    near(material.albedoColor.g, h(u, .5, .5, -.5, .25));
    near(material.albedoColor.b, h(u, .75, .25, 0, -.25));
    near(material.alpha, h(u, .5, .5, .25, -.5));
    near(light.intensity, h(u, 10, 2, 8, -5));
    near(light.diffuse.r, h(u, .5, .5, .5, 0));
    near(light.diffuse.g, h(u, .5, .5, 0, -.25));
    near(light.diffuse.b, h(u, .5, .5, -.5, .25));
    near(camera.fov, u <= .25 ? h(4*u, .8, 2.85, 2, .5, .5) : h((4*u-1)/3, 2.85, 2.85, .6, -.6, 1.5));
  }
  console.log('Babylon.js: 97 cubic material, perspective and punctual light states OK');
  scene.dispose();
  engine.dispose();
  process.exit(0);
}
const optics = animationGroups.find(group => group.name === 'Optics');
if (optics) {
  // NullEngine plays camera.fov and punctual diffuse/intensity. Cubic ranges are not played or claimed.
  // Property values only: no pixels and no candela falloff.
  const camera = scene.cameras.find(item => item.name === 'Eye');
  const light = scene.lights.find(item => item.name === 'Lamp');
  assert.ok(camera && light, 'Babylon.js did not instantiate the perspective camera or punctual light');
  optics.stop();
  optics.start(false);
  optics.pause();
  for (const u of [0, .25, .5, .75, 1]) {
    optics.goToFrame(optics.to * u);
    const yfov = 0.8 + 0.4 * u;
    const color = [1 - u, 1 - 0.5 * u, 1];
    const intensity = .5 <= u && u < 1 ? 4 : 1;
    const diffuse = [light.diffuse.r, light.diffuse.g, light.diffuse.b];
    assert.ok(Math.abs(camera.fov - yfov) < 1e-4, `fov ${camera.fov} != ${yfov}`);
    assert.ok(Math.abs(light.intensity - intensity) < 1e-4, `intensity ${light.intensity} != ${intensity}`);
    color.forEach((value, index) => assert.ok(Math.abs(diffuse[index] - value) < 1e-4, `color ${diffuse}`));
  }
  console.log('Babylon.js: perspective yfov and punctual color/intensity playback OK');
  scene.dispose();
  engine.dispose();
  process.exit(0);
}
const flag = meshes.find(mesh => mesh.name === 'Flag');
const clip = animationGroups.find(group => group.name === 'Change');
clip.stop();
clip.start(false);
clip.pause();
function near(value, expected) {
  assert.ok(Math.abs(value - expected) < 1e-6, `${value} != ${expected}`);
}
for (let i = 0; i <= 16; i++) {
  const u = i / 16;
  clip.goToFrame(clip.to * u);
  near(flag.position.x, 2*u*(1 + u - u*u));
  near(flag.scaling.y, .5 <= u && u < 1 ? 2 : 1);
  near(Math.abs(flag.rotationQuaternion.z), Math.sin(u * Math.PI / 3));
  near(flag.morphTargetManager.getTarget(0).influence, u);
  near(flag.morphTargetManager.getTarget(1).influence, 1-u);
  near(flag.material.roughness, .25 + .5*u);
}
console.log('Babylon.js: 17 poses, TRS, two morphs and material pointer OK');
scene.dispose();
engine.dispose();
