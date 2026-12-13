// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {MathUtils} from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {validateBytes} from 'gltf-validator';

const data = await readFile(process.argv[2]);
const {issues} = await validateBytes(data);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
assert.equal(issues.truncated, false);
assert.deepEqual(issues.messages.filter(item => item.code === 'UNSUPPORTED_EXTENSION'), []);
const warnings = issues.messages.filter(item => item.severity === 1).map(item => item.code);
assert.deepEqual(warnings, ['GLB_UNKNOWN_CHUNK_TYPE']);
const {scene} = await new GLTFLoader().parseAsync(
  data.buffer.slice(data.byteOffset, data.byteOffset + data.length), '');

const hero = scene.getObjectByName('Hero');
assert.ok(hero.isPerspectiveCamera);
assert.ok(Math.abs(hero.fov - MathUtils.radToDeg(0.5)) < 1e-5);
assert.equal(hero.aspect, 1.5);
assert.equal(hero.near, 0.25);
assert.equal(hero.far, 100);

const map = scene.getObjectByName('Map');
assert.ok(map.isOrthographicCamera);
assert.equal(map.left, -2.5);
assert.equal(map.right, 2.5);
assert.equal(map.top, 4);
assert.equal(map.bottom, -4);
assert.equal(map.near, 0);
assert.equal(map.far, 64);

function channels(light) {
  return light.color.toArray();
}
const sun = scene.getObjectByName('Sun');
assert.ok(sun.isDirectionalLight);
assert.equal(sun.intensity, 3.5);
assert.deepEqual(channels(sun), [1, 0.5, 0.25]);

const bulb = scene.getObjectByName('Bulb');
assert.ok(bulb.isPointLight);
assert.equal(bulb.intensity, 12);
assert.equal(bulb.distance, 4.5);
assert.deepEqual(channels(bulb), [0, 0.5, 1]);

const spot = scene.getObjectByName('Spot');
assert.ok(spot.isSpotLight);
assert.equal(spot.intensity, 16);
assert.equal(spot.distance, 9);
assert.equal(spot.angle, 0.5);
assert.equal(spot.penumbra, 0.5);
assert.deepEqual(channels(spot), [1, 0.5, 0.25]);

const fill = scene.getObjectByName('Fill');
assert.ok(fill.isPointLight);
assert.equal(fill.intensity, 2);
assert.equal(fill.distance, 3);
assert.deepEqual(channels(fill), [0.5, 0.5, 0.5]);

const prop = scene.getObjectByName('Prop');
assert.ok(prop.isMesh);
assert.equal(prop.geometry.getAttribute('position').count, 3);
console.log('Validator: 0 errors; Three.js loaded perspective, orthographic, directional, point and spot');
