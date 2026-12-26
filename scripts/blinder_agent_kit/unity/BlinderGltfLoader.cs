// SPDX-FileCopyrightText: 2026 Blinder Contributors
// SPDX-License-Identifier: GPL-3.0-or-later

// Thin Unity helper. Pair it with UnityGLTF or glTFast to load the delivered
// GLB, then call ReadRuntime on the glTF JSON text.
//
//   var runtime = BlinderGltfLoader.ReadRuntime(json);
//   Debug.Log(runtime.SceneId);

using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

public static class BlinderGltfLoader
{
    public sealed class Runtime
    {
        public string SceneId;
        public readonly List<string> NodeIds = new List<string>();
        public readonly List<string> Events = new List<string>();
    }

    public static Runtime ReadRuntime(string gltfJson)
    {
        if (string.IsNullOrEmpty(gltfJson))
            throw new ArgumentException("glTF JSON is empty");
        var runtime = new Runtime();
        var scene = Regex.Match(gltfJson, "\"blinder_runtime\"\\s*:\\s*\\{[^}]*\"id\"\\s*:\\s*\"([^\"]+)\"");
        if (scene.Success)
            runtime.SceneId = scene.Groups[1].Value;
        foreach (Match match in Regex.Matches(gltfJson, "\"id\"\\s*:\\s*\"(node_[^\"]+)\""))
            runtime.NodeIds.Add(match.Groups[1].Value);
        foreach (Match match in Regex.Matches(gltfJson, "\"action\"\\s*:\\s*\"([^\"]+)\""))
            runtime.Events.Add(match.Groups[1].Value);
        return runtime;
    }
}
