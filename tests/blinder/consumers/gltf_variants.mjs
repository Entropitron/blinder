// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Selects each KHR_materials_variants name in NullEngine and restores the default.
// Expected factors come from the glTF materials the file points at, not from Blinder.

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {ImportMeshAsync, NullEngine, Scene} from '@babylonjs/core';
import '@babylonjs/loaders/glTF/index.js';
import {KHR_materials_variants} from '@babylonjs/loaders/glTF/2.0/Extensions/KHR_materials_variants.js';
import {validateBytes} from 'gltf-validator';

const bytes = new Uint8Array(await readFile(process.argv[2]));
const {issues} = await validateBytes(bytes);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
assert.equal(issues.truncated, false);
assert.deepEqual(issues.messages.filter(item => item.code === 'UNSUPPORTED_EXTENSION'), []);
console.log('Khronos GLB validator:', issues.messages.map(item => item.code));

function document() {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const length = view.getUint32(12, true);
  return JSON.parse(new TextDecoder().decode(bytes.subarray(20, 20 + length)));
}

function factors(material) {
  const pbr = material.pbrMetallicRoughness || {};
  const color = pbr.baseColorFactor || [1, 1, 1, 1];
  return {
    color: color.slice(0, 3),
    metallic: pbr.metallicFactor === undefined ? 1 : pbr.metallicFactor,
    roughness: pbr.roughnessFactor === undefined ? 1 : pbr.roughnessFactor,
  };
}

function slots(doc) {
  const names = doc.extensions.KHR_materials_variants.variants.map((item) => item.name);
  return {
    names,
    slots: doc.meshes.flatMap((mesh, meshIndex) => mesh.primitives.map((primitive, primitiveIndex) => {
      const node = doc.nodes.find((item) => item.mesh === meshIndex);
      const assigned = new Map();
      for (const mapping of primitive.extensions?.KHR_materials_variants?.mappings || []) {
        for (const index of mapping.variants) assigned.set(names[index], factors(doc.materials[mapping.material]));
      }
      return {
        name: mesh.primitives.length === 1 ? node.name : `${node.name}_primitive${primitiveIndex}`,
        fallback: factors(doc.materials[primitive.material]),
        variants: assigned,
      };
    })),
  };
}

const spec = slots(document());
const engine = new NullEngine();
const scene = new Scene(engine);
scene.useRightHandedSystem = true;
await ImportMeshAsync(bytes, scene, {pluginExtension: '.glb'});
const root = scene.getMeshByName('__root__');
const available = KHR_materials_variants.GetAvailableVariants(root);
assert.deepEqual(new Set(available), new Set(spec.names));

function live(slot) {
  const mesh = scene.getMeshByName(slot.name);
  assert.ok(mesh?.material, `missing ${slot.name}`);
  return {
    color: [mesh.material.albedoColor.r, mesh.material.albedoColor.g, mesh.material.albedoColor.b],
    metallic: mesh.material.metallic,
    roughness: mesh.material.roughness,
  };
}

function same(actual, expected, label) {
  assert.ok(Math.abs(actual.metallic - expected.metallic) < 1e-4, `${label} metallic`);
  assert.ok(Math.abs(actual.roughness - expected.roughness) < 1e-4, `${label} roughness`);
  expected.color.forEach((value, index) => {
    assert.ok(Math.abs(actual.color[index] - value) < 1e-4, `${label} color ${actual.color}`);
  });
}

for (const name of spec.names) {
  KHR_materials_variants.Reset(root);
  for (const slot of spec.slots) same(live(slot), slot.fallback, `${slot.name} default`);
  KHR_materials_variants.SelectVariant(root, name);
  for (const slot of spec.slots) {
    same(live(slot), slot.variants.get(name) || slot.fallback, `${slot.name} ${name}`);
  }
  KHR_materials_variants.Reset(root);
  for (const slot of spec.slots) same(live(slot), slot.fallback, `${slot.name} restored`);
}
console.log(`Babylon.js: ${spec.names.length} material variants selected and restored`);
scene.dispose();
engine.dispose();
