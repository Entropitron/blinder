#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline controls for declarations, fixture identity, independent readers and mixed outcomes."""

from copy import deepcopy
import unittest
from unittest.mock import patch

import coverage_registry as registry
import interchange_evidence as evidence
from interchange_evidence_test import run
from interchange_inventory import gltf_inventory


def cells(report, feature):
    return registry.build(report)["features"][feature]["operations"]


def report(*results):
    return evidence.build(results, __file__)


class Coverage(unittest.TestCase):
    def test_inventory(self):
        catalog = registry.build()
        features = catalog["features"]
        self.assertEqual(set(catalog["counts"]), {"declared", "unclaimed"})
        self.assertEqual(sum(catalog["counts"].values()), len(features)*len(evidence.OPERATIONS))
        self.assertEqual(features["KHR_materials_diffuse_roughness"]["group"], "outside glTF snapshot")
        self.assertEqual(features["KHR_materials_pbrSpecularGlossiness"]["group"], "glTF Archived")
        self.assertEqual(features["usd.AuthorshipAPI"]["plugins"], {"0.26.11": "usdMedia"})
        self.assertIn("usd.Cylinder_1", features)
        self.assertIn("usd.Cylinder", features)
        self.assertEqual(cells(None, "usd.PhysicsCollisionAPI")["playback"]["status"], "unclaimed")
        self.assertEqual(cells(None, "KHR_materials_diffuse_roughness")["validate"]["status"], "unclaimed")
        self.assertEqual(cells(None, "KHR_materials_clearcoat")["validate"]["status"], "declared")
        for truncated in (True, False):
            with self.assertRaises(ValueError):
                gltf_inventory({"sha": "0"*40, "truncated": truncated, "tree": []})

    def test_no_inference_from_prose(self):
        a = evidence.Check("a", "Same words: KHR_lights_punctual", "read", {}, feature="gltf.camera")
        b = a._replace(suite="b", feature="KHR_lights_punctual")
        c = a._replace(suite="c", feature=None)
        with patch.object(evidence, "CHECKS", (a, b, c)), patch.object(registry, "CHECKS", (a, b, c)):
            result = report(run("a_test.py", []), run("c_test.py", []))
            self.assertEqual(cells(result, "gltf.camera")["read"]["status"], "recorded")
            self.assertEqual(cells(result, "KHR_lights_punctual")["read"]["status"], "missing")
            del result["checks"][0]["feature"]
            self.assertEqual(cells(result, "gltf.camera")["read"]["status"], "missing")

    def test_only_claimed_results(self):
        fixture = report(run("gltf_vertex_skin_test.py", []))
        row = next(row for row in fixture["checks"] if row["suite"] == "gltf_vertex_skin_test.py")
        for field, value in (("suite", "other_test.py"), ("scope", row["scope"] + " preview"),
                             ("feature", "usd.Skeleton"), ("feature", "unknown")):
            bad = deepcopy(row)
            bad[field] = value
            with self.assertRaises(ValueError):
                registry.build(dict(fixture, checks=[bad]))
        for reader, status, version in (("quicklook", "passed", "1"), ("gltf-validator", "passed", "2"),
                                        ("three", "passed", None), ("three", "unsure", "1")):
            bad = deepcopy(row)
            bad["evidence"]["playback"].append({"reader": reader, "status": status, "version": version})
            with self.assertRaises(ValueError):
                registry.build(dict(fixture, checks=[bad]))
        with self.assertRaises(ValueError):
            registry.build(dict(fixture, checks=[row, row]))
        with self.assertRaises(ValueError):
            registry.build(dict(fixture, catalog_sha256="stale"))
        for field, value in (("executable_sha256", "invalid"), ("suites_passed", "true"), ("checks", {})):
            with self.assertRaises(ValueError):
                registry.build(dict(fixture, **{field: value}))
        for op in ("playback", "unknown"):
            bad = deepcopy(row)
            bad["evidence"][op] = [{"reader": "blinder", "status": "passed"}] * 2
            with self.assertRaises(ValueError):
                registry.build(dict(fixture, checks=[bad]))

    def test_missing_skipped_mixed(self):
        result = report(run("gltf_cubic_import_test.py", []))
        sampler = "gltf.animation.sampler"
        self.assertEqual(cells(result, sampler)["read"]["status"], "recorded")
        self.assertEqual(cells(result, sampler)["playback"]["status"], "partial")
        self.assertEqual(cells(result, sampler)["validate"]["status"], "missing")
        result["suites_passed"] = False
        for row in result["checks"]:
            if row.get("feature") == sampler:
                row["evidence"]["validate"] = [{"reader": "gltf-validator", "status": "skipped"}]
                row["evidence"]["playback"].append({"reader": "three", "status": "failed"})
        self.assertEqual(cells(result, sampler)["validate"]["status"], "skipped")
        self.assertEqual(cells(result, sampler)["playback"]["status"], "mixed")
        failed = report(run("gltf_cubic_import_test.py", ["--consumers"], False))
        self.assertEqual(cells(failed, sampler)["playback"]["status"], "failed")
        self.assertFalse(registry.build(failed)["suites_passed"])

    def test_consumer_gates(self):
        result = report(run("meshopt_test.py", []), run("usd_stack_test.py", []))
        self.assertEqual(cells(result, "KHR_meshopt_compression")["read"]["status"], "missing")
        self.assertEqual(cells(result, "EXT_meshopt_compression")["read"]["status"], "partial")
        self.assertEqual(cells(result, "KHR_draco_mesh_compression")["read"]["status"], "missing")
        self.assertEqual(cells(result, "KHR_draco_mesh_compression")["read"]["sources"][0]["required_flags"],
                         ["--require-full"])
        for source in cells(result, "KHR_meshopt_compression")["read"]["sources"]:
            self.assertEqual(source["required_flags"], ["--consumers"])

        def version(command, **kwargs):
            return {"a": "0.26.8", "b": "0.26.11"}[command[0]]

        with patch.object(evidence.subprocess, "check_output", side_effect=version) as probe:
            flags = ["--usd-python", "a", "--usd-python=b"]
            result = report(run("usd_clips_test.py", flags), run("usd_author_test.py", flags),
                            run("usd_reference_test.py", flags))
            self.assertEqual(probe.call_count, 2)
        for feature, versions in (("usd.ClipsAPI", {"0.26.8", "0.26.11"}), ("usd.sublayers", {"0.26.11"}),
                                  ("usd.layer-offsets", {"0.26.8", "0.26.11"})):
            cell = cells(result, feature)["playback"]
            self.assertEqual({r["version"] for r in cell["sources"] if r["reader"] == "usd-core"}, versions)


if __name__ == "__main__":
    # run_suite.py supplies the executable path; these controls need no installed packages.
    unittest.main(argv=[__file__])
