// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Transcode the first texture's embedded KHR_texture_basisu image to raw RGBA8.
// Rows are bottom-up, with no color transform, so Python can compare bytes.
// BC7 is checked by compressed block size only.
//
//   node gltf_basisu.cjs FILE.glb OUT.rgba [OUT.json [OUT.mips.rgba]]
//
// OUT.json is optional. It is a compact object of exact transcoded byte lengths
// from Three's pinned Basis WASM, one entry per stored mip (layer 0, face 0):
// bc7_rgba, etc2_rgba, astc_4x4_rgba, rgba8. Each length is the buffer
// transcodeImage filled, not a block-size estimate.
// OUT.mips.rgba, with OUT.json, is those RGBA32 levels concatenated bottom-up
// at the original mip size, level 0 first.

const fs = require('fs');
const os = require('os');
const path = require('path');
const {createRequire} = require('module');

const RGBA32 = 13;
const BC7_M5 = 7;
const ETC2_RGBA = 1;
const ASTC_4x4_RGBA = 10;
const KTX2 = Buffer.from([0xab, 0x4b, 0x54, 0x58, 0x20, 0x32, 0x30, 0xbb, 0x0d, 0x0a, 0x1a, 0x0a]);
const ORACLE_FORMATS = [
  ['bc7_rgba', BC7_M5],
  ['etc2_rgba', ETC2_RGBA],
  ['astc_4x4_rgba', ASTC_4x4_RGBA],
  ['rgba8', RGBA32],
];

async function basisModule() {
  const requireHere = createRequire(path.join(__dirname, 'package.json'));
  const root = path.resolve(path.dirname(requireHere.resolve('three')), '..');
  const dir = path.join(root, 'examples/jsm/libs/basis');
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'gltf-basisu-'));
  const glue = path.join(scratch, 'basis_transcoder.cjs');
  try {
    // The three package is "type": "module", so load the pinned glue as CommonJS.
    fs.copyFileSync(path.join(dir, 'basis_transcoder.js'), glue);
    const wasm = fs.readFileSync(path.join(dir, 'basis_transcoder.wasm'));
    return await require(glue)({wasmBinary: wasm});
  } finally {
    fs.rmSync(scratch, {recursive: true, force: true});
  }
}

function readGlb(file) {
  const raw = fs.readFileSync(file);
  if (raw.length < 20 || raw.toString('utf8', 0, 4) !== 'glTF') throw new Error('not a GLB');
  let doc = null;
  const parts = [];
  for (let offset = 12; offset + 8 <= raw.length;) {
    const length = raw.readUInt32LE(offset);
    const kind = raw.readUInt32LE(offset + 4);
    const chunk = raw.subarray(offset + 8, offset + 8 + length);
    offset += 8 + length;
    if (kind === 0x4e4f534a) doc = JSON.parse(chunk.toString('utf8'));
    else if (kind === 0x004e4942) parts.push(chunk);
  }
  if (!doc) throw new Error('GLB has no JSON chunk');
  return {doc, bin: Buffer.concat(parts)};
}

function basisPayload(doc, bin) {
  const source = doc.textures?.[0]?.extensions?.KHR_texture_basisu?.source;
  if (!Number.isInteger(source)) throw new Error('first texture has no KHR_texture_basisu source');
  const image = doc.images?.[source];
  if (!image || image.mimeType !== 'image/ktx2' || !Number.isInteger(image.bufferView)) {
    throw new Error('KHR_texture_basisu source is not an embedded image/ktx2');
  }
  const view = doc.bufferViews[image.bufferView];
  const start = view.byteOffset || 0;
  const bytes = bin.subarray(start, start + view.byteLength);
  if (bytes.length < 28 || !bytes.subarray(0, 12).equals(KTX2)) throw new Error('embedded image is not KTX2');
  const width = bytes.readUInt32LE(20);
  const height = bytes.readUInt32LE(24);
  if (width < 1 || height < 1 || width % 4 || height % 4) {
    throw new Error(`invalid KTX2 dimensions ${width}x${height}`);
  }
  return {bytes, width, height};
}

function transcode(mod, payload, format) {
  const file = new mod.KTX2File(new Uint8Array(payload));
  try {
    if (!file.isValid() || !file.startTranscoding()) throw new Error('KTX2 transcode failed');
    const dst = new Uint8Array(file.getImageTranscodedSizeInBytes(0, 0, 0, format));
    if (!file.transcodeImage(dst, 0, 0, 0, format, 0, -1, -1)) throw new Error('transcodeImage failed');
    return {width: file.getWidth(), height: file.getHeight(), data: Buffer.from(dst)};
  } finally {
    file.close();
    file.delete();
  }
}

function bottomUp(data, width, height) {
  const stride = width * 4;
  const out = Buffer.alloc(data.length);
  for (let y = 0; y < height; y++) data.copy(out, (height - 1 - y) * stride, y * stride, (y + 1) * stride);
  return out;
}

function transcodedLevelLengths(mod, payload, format, rgbaParts) {
  const file = new mod.KTX2File(new Uint8Array(payload));
  try {
    if (!file.isValid()) throw new Error('KTX2 transcode failed');
    const levels = file.getLevels();
    const stored = payload.readUInt32LE(40);
    const faces = file.getFaces();
    const layers = file.getLayers() || 1;
    if (!Number.isInteger(levels) || levels < 1 || levels !== stored) {
      throw new Error(`stored mip count ${levels} does not match KTX2 levelCount ${stored}`);
    }
    if (faces !== 1 || layers !== 1) throw new Error('KTX2 oracle expects one face and one layer');
    if (!file.startTranscoding()) throw new Error('KTX2 transcode failed');
    const lengths = [];
    for (let level = 0; level < levels; level++) {
      const size = file.getImageTranscodedSizeInBytes(level, 0, 0, format);
      if (!Number.isInteger(size) || size < 1) throw new Error(`empty transcode size at level ${level}`);
      const dst = new Uint8Array(size);
      if (!file.transcodeImage(dst, level, 0, 0, format, 0, -1, -1)) {
        throw new Error(`transcodeImage failed at level ${level}`);
      }
      if (rgbaParts) {
        const info = file.getImageLevelInfo(level, 0, 0);
        const width = info.origWidth;
        const height = info.origHeight;
        const expect = width * height * 4;
        if (!width || !height || dst.byteLength !== expect) {
          throw new Error(`RGBA32 level ${level} is ${dst.byteLength} bytes, expected ${width}x${height}`);
        }
        rgbaParts.push(bottomUp(Buffer.from(dst), width, height));
      }
      lengths.push(dst.byteLength);
    }
    return lengths;
  } finally {
    file.close();
    file.delete();
  }
}

async function main() {
  const [input, output, oraclePath, mipsPath] = process.argv.slice(2);
  if (!input || !output || (mipsPath && !oraclePath)) {
    console.error('usage: node gltf_basisu.cjs FILE.glb OUT.rgba [OUT.json [OUT.mips.rgba]]');
    process.exit(1);
  }
  const {doc, bin} = readGlb(input);
  const image = basisPayload(doc, bin);
  const mod = await basisModule();
  mod.initializeBasis();
  const rgba = transcode(mod, image.bytes, RGBA32);
  if (rgba.width !== image.width || rgba.height !== image.height) {
    throw new Error(`transcoder dimensions ${rgba.width}x${rgba.height} differ from the KTX2 header`);
  }
  if (rgba.data.length !== image.width * image.height * 4) throw new Error('RGBA32 byte count is not width*height*4');
  const raw = bottomUp(rgba.data, image.width, image.height);
  fs.writeFileSync(output, raw);
  const bc7 = transcode(mod, image.bytes, BC7_M5);
  const expected = Math.ceil(image.width / 4) * Math.ceil(image.height / 4) * 16;
  if (bc7.data.length !== expected) throw new Error(`BC7_M5 is ${bc7.data.length} bytes, expected ${expected}`);
  if (oraclePath) {
    const oracle = {};
    const rgbaParts = mipsPath ? [] : null;
    for (const [key, format] of ORACLE_FORMATS) {
      oracle[key] = transcodedLevelLengths(mod, image.bytes, format, format === RGBA32 ? rgbaParts : null);
    }
    const count = oracle.rgba8.length;
    for (const key of Object.keys(oracle)) {
      if (oracle[key].length !== count) throw new Error(`${key} mip count differs from rgba8`);
    }
    if (oracle.rgba8[0] !== rgba.data.length || oracle.bc7_rgba[0] !== bc7.data.length) {
      throw new Error('level 0 transcoded length does not match the base transcode');
    }
    if (rgbaParts) {
      if (rgbaParts.length !== count || !rgbaParts[0].equals(raw)) {
        throw new Error('RGBA mip chain does not match the base image');
      }
      const packed = Buffer.concat(rgbaParts);
      if (packed.length !== oracle.rgba8.reduce((sum, n) => sum + n, 0)) {
        throw new Error('packed RGBA mip length does not match rgba8');
      }
      fs.writeFileSync(mipsPath, packed);
    }
    fs.writeFileSync(oraclePath, JSON.stringify(oracle));
  }
  console.log(`gltf basisu: ${image.width}x${image.height} rgba=${raw.length} bottom-up; bc7_m5 bytes=${bc7.data.length} expected=${expected}`);
}

main().catch((error) => {
  console.error(error.message || error);
  process.exit(1);
});
