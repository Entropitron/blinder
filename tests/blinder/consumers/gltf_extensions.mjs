// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Khronos glTF Validator 2.0.0-dev.3.10 plus Babylon.js 9.39.0 NullEngine.
// Runtime fields are the ones those loaders write:
//   subSurface.translucencyIntensity / tintColor
//   isVisible, isPickable, _isPointerMovePickable
//   __root__.metadata.xmp

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {ImportMeshAsync, NullEngine, Scene} from '@babylonjs/core';
import '@babylonjs/loaders/glTF/index.js';
import {validateBytes} from 'gltf-validator';

const bytes = new Uint8Array(await readFile(process.argv[2]));
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
assert.equal(issues.truncated, false);

function document() {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const length = view.getUint32(12, true);
  return JSON.parse(new TextDecoder().decode(bytes.subarray(20, 20 + length)));
}

const doc = document();
const skipped = issues.messages.filter((item) => item.code === 'UNSUPPORTED_EXTENSION');
const names = skipped.map(({pointer}) => {
  assert.match(pointer, /^\/extensionsUsed\/\d+$/);
  return doc.extensionsUsed[Number(pointer.split('/')[2])];
});
assert.deepEqual(names, [
  'KHR_node_visibility',
  'KHR_node_selectability',
  'KHR_node_hoverability',
  'KHR_materials_diffuse_transmission',
  'KHR_xmp_json_ld',
], `Unexpected validator skips: ${JSON.stringify(skipped)}`);

const engine = new NullEngine();
const scene = new Scene(engine);
scene.useRightHandedSystem = true;
await ImportMeshAsync(bytes, scene, {pluginExtension: '.glb'});

function mesh(name) {
  const found = scene.getMeshByName(name);
  assert.ok(found, `missing ${name}; have ${scene.meshes.map((item) => item.name).join(', ')}`);
  return found;
}

const hidden = mesh('Hidden');
const shown = mesh('Shown');
assert.equal(hidden.isVisible, false);
assert.equal(hidden.inheritVisibility, true);
assert.equal(hidden.isPickable, false);
assert.equal(hidden._isPointerMovePickable, true);
assert.equal(shown.isVisible, true);
assert.equal(shown.inheritVisibility, true);
assert.equal(shown.isPickable, true);
assert.equal(shown._isPointerMovePickable, false);

for (const node of [hidden, shown]) {
  const material = node.material;
  assert.equal(material.subSurface.isTranslucencyEnabled, true);
  assert.equal(material.subSurface.translucencyIntensity, 0.5);
  assert.equal(material.subSurface.tintColor.r, 0.25);
  assert.equal(material.subSurface.tintColor.g, 0.5);
  assert.equal(material.subSurface.tintColor.b, 0.75);
  assert.equal(material.subSurface.volumeIndexOfRefraction, 1);
  assert.equal(material.subSurface.minimumThickness, 0);
  assert.equal(material.subSurface.maximumThickness, 0);
}

const root = mesh('__root__');
assert.deepEqual(root.metadata.xmp, {
  '@context': {dc: 'http://purl.org/dc/elements/1.1/'},
  'dc:title': 'Sample',
  'dc:creator': ['Blinder'],
});
scene.dispose();
engine.dispose();
if (process.argv[3]) {
  const webpBytes = new Uint8Array(await readFile(process.argv[3]));
  const webpCheck = await validateBytes(webpBytes);
  assert.equal(webpCheck.issues.numErrors, 0, JSON.stringify(webpCheck.issues.messages));
  assert.equal(webpCheck.issues.truncated, false);
}
console.log('Babylon.js 9.39.0 loaded diffuse transmission, node flags, and XMP');
