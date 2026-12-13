import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {validateBytes} from 'gltf-validator';
import {NullEngine} from '@babylonjs/core/Engines/nullEngine.js';
import {Scene} from '@babylonjs/core/scene.js';
import {ImportMeshAsync} from '@babylonjs/core/Loading/sceneLoader.js';
import '@babylonjs/loaders/glTF/index.js';

const bytes = new Uint8Array(await readFile(process.argv[2]));
const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
const jsonLength = view.getUint32(12, true);
const document = JSON.parse(new TextDecoder().decode(bytes.subarray(20, 20 + jsonLength)));
const {issues} = await validateBytes(bytes);
assert.equal(issues.truncated, false);
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages.filter((item) => item.severity === 0)));
const skipped = new Set(issues.messages.filter((item) => item.code === 'UNSUPPORTED_EXTENSION').map((item) => {
  const match = item.message.match(/'([^']+)'/);
  return match[1];
}));
assert.equal(skipped.has('KHR_materials_pbrSpecularGlossiness'), false);
for (const name of document.extensionsUsed) {
  if (name !== 'KHR_materials_pbrSpecularGlossiness')
    assert.ok(skipped.has(name), name);
}

function near(actual, expected, label) {
  assert.ok(Math.abs(actual - expected) < 1e-5, `${label}: ${actual} vs ${expected}`);
}
const readable = new Uint8Array(await readFile(process.argv[3]));
const engine = new NullEngine();
const scene = new Scene(engine);
scene.useRightHandedSystem = true;
const imported = await ImportMeshAsync(readable, scene, {pluginExtension: '.glb'});
const material = imported.meshes.map((mesh) => mesh.material).find(Boolean);
assert.equal(material.getClassName(), 'PBRMaterial');
near(material.albedoColor.r, 0.2, 'diffuse r');
near(material.albedoColor.g, 0.4, 'diffuse g');
near(material.albedoColor.b, 0.6, 'diffuse b');
near(material.alpha, 1, 'diffuse a');
near(material.microSurface, 0.5, 'glossiness');
near(material.reflectivityColor.r, 0.3, 'specular r');
near(material.reflectivityColor.g, 0.5, 'specular g');
near(material.reflectivityColor.b, 0.7, 'specular b');
scene.dispose();
engine.dispose();
console.log('Validator checked specular-glossiness; Babylon.js read its factors');
