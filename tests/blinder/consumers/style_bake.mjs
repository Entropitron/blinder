// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {validateBytes} from 'gltf-validator';

const bytes = await readFile(process.argv[2]);
const {issues, info} = await validateBytes(bytes);
assert.equal(issues.numErrors + issues.numWarnings, 0, JSON.stringify(issues.messages));
assert.equal(info.animationCount, 2);
assert.equal(info.hasSkins, true);
assert.equal(info.totalTriangleCount, 11032);
assert.ok(info.extensionsUsed.includes('KHR_materials_unlit'));
