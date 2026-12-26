// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

/** Load a delivered GLB with Babylon.js and return Blinder runtime IDs when present. */

export function readRuntimeFromJson(json) {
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

export async function loadBlinderGlb(scene, url) {
  const core = await import('@babylonjs/core');
  await import('@babylonjs/loaders/glTF');
  const result = await core.SceneLoader.ImportMeshAsync('', '', url, scene);
  let runtime = {scene: null, nodes: [], events: {}};
  const metadata = scene.metadata ?? {};
  if (metadata.gltf?.extras?.blinder_runtime || metadata.blinder_runtime) {
    runtime.scene = metadata.gltf?.extras?.blinder_runtime ?? metadata.blinder_runtime;
  }
  return {meshes: result.meshes, runtime, result};
}
