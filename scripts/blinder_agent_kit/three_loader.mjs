// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

/** Load a delivered GLB with Three.js and return Blinder runtime IDs when present. */

function runtimeFromGltf(gltf) {
  const parser = gltf.parser;
  const json = parser?.json ?? {};
  const scenes = json.scenes ?? [];
  const scene = scenes[json.scene ?? 0] ?? {};
  const nodes = [];
  for (const node of json.nodes ?? []) {
    const block = node?.extras?.blinder_runtime;
    if (block) nodes.push({name: node.name ?? null, ...block});
  }
  return {
    scene: scene?.extras?.blinder_runtime ?? null,
    nodes,
    events: scene?.extras?.blinder_runtime?.components ?? {},
  };
}

export async function loadBlinderGlb(url, loader) {
  const active = loader ?? new (await import('three/addons/loaders/GLTFLoader.js')).GLTFLoader();
  const gltf = await active.loadAsync(url);
  return {scene: gltf.scene, runtime: runtimeFromGltf(gltf), gltf};
}

export function readRuntimeFromJson(json) {
  return runtimeFromGltf({parser: {json}});
}
