// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {validateBytes} from 'gltf-validator';

for (const tier of ['desktop', 'mobile']) {
  const bytes = await readFile(join(process.argv[2], tier, 'asset.glb'));
  const {issues} = await validateBytes(bytes);
  assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages));
  const doc = JSON.parse(bytes.subarray(20, 20 + bytes.readUInt32LE(12)));
  const glass = doc.materials.find(m => m.name === 'Glass');
  assert.equal(glass.extensions.KHR_materials_transmission.transmissionFactor, 1);
  const paint = doc.materials.find(m => m.name === 'Paint');
  const pbr = paint.pbrMetallicRoughness;
  for (const tex of [pbr.baseColorTexture, pbr.metallicRoughnessTexture, paint.normalTexture]) {
    const image = doc.images[doc.textures[tex.index].source];
    assert.equal(image.mimeType, 'image/png');
    const offset = doc.bufferViews[image.bufferView].byteOffset ?? 0;
    const png = 28 + bytes.readUInt32LE(12) + offset;
    for (const field of [16, 20]) assert.equal(bytes.readUInt32BE(png + field), tier === 'mobile' ? 256 : 512);
  }
  assert.deepEqual(doc.nodes.map(n => n.extras.blinder_runtime.id).sort(),
                   ['sonde.controls', 'sonde.display', 'sonde.fasteners', 'sonde.hardware', 'sonde.housing']);
  console.log(tier, `${bytes.length} bytes`, issues.numErrors, 'errors,', issues.numWarnings, 'warnings');
}
