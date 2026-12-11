"""Regression coverage for the frozen Pokémon reference projection."""

import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from Scripts.pokemon_reference_projection import Projection, encode, finding_changes, project, typed_scalar
from Scripts.pokemon_reference_verification import (
    CATALOG_NAME, compare_metrics, load_baseline, main, reconcile, record_differences, safe_output, verify_typed_fixture,
)

BASELINE = Path(__file__).resolve().parents[1] / "DataPipeline/PokemonReferenceBaseline/projection-manifest.json"


class PokemonReferenceVerificationTests(unittest.TestCase):
    def test_frozen_encoding_orders_utf8_and_includes_empty_buckets(self):
        projection = Projection(["abilities"], ["scarlet"])
        projection.emit("abilities", "scarlet", "records", ["É"], {"z": "null", "a": "string:é"})
        projection.emit("abilities", "scarlet", "records", ["B"], {})
        expected = ('["abilities","scarlet",["B"],{}]\n'
                    '["abilities","scarlet",["É"],{"a":"string:é","z":"null"}]\n').encode()
        metrics = projection.metrics()
        self.assertEqual(metrics["total"]["records"], {"count": 2, "sha256": hashlib.sha256(expected).hexdigest()})
        empty = {"count": 0, "sha256": hashlib.sha256(b"").hexdigest()}
        self.assertEqual(metrics["byFamilyAndDataset"]["abilities"]["global"]["records"], empty)
        self.assertEqual(metrics["byDataset"]["scarlet"]["relationships"], empty)

    def test_repeated_keys_are_rejected_before_replacing_values(self):
        projection = Projection(["pokemon"], ["red"])
        projection.emit("pokemon", "red", "records", ["red", 84], "Doduo")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            projection.emit("pokemon", "red", "records", ["red", 84], "Dodrio")

    def test_missing_and_changed_findings_are_detected_with_identical_semantics(self):
        base = {"phase": "database", "scope": "projected", "code": "duplicate_stable_key",
                "entity": "StoredPokemon", "key": "same", "message": "Found 3 records with the same stable key",
                "severity": "warning", "occurrences": 2}
        for actual in ([], [dict(base, severity="info")], [dict(base, occurrences=1)],
                       [dict(base, message="Found 2 records with the same stable key")]):
            with self.subTest(actual=actual):
                self.assertTrue(finding_changes([base], actual))
        self.assertFalse(finding_changes([base], [dict(base)]))
        self.assertTrue(finding_changes([], [base]))

    def test_full_capture_and_projected_input_findings_are_content_bound(self):
        baseline = load_baseline(BASELINE)
        self.assertEqual(baseline["manifest"]["total"]["records"]["count"], 114766)
        self.assertEqual(baseline["manifest"]["total"]["relationships"]["count"], 186042)
        original = baseline["findings"]["entries"]
        self.assertEqual(sum(x["occurrences"] for x in original if x["scope"] == "projected"), 28)
        with tempfile.TemporaryDirectory() as directory:
            portable = Path(directory) / "portable"
            shutil.copytree(BASELINE.parent, portable)
            modified = portable / BASELINE.name
            self.assertEqual(load_baseline(modified), baseline)
            data = json.loads(BASELINE.read_bytes())
            data["semanticDigest"] = "0" * 64
            modified.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "frozen.*manifest"):
                load_baseline(modified)

    def test_native_numeric_encoding_preserves_zero_and_optional_values(self):
        strings = {"4049000000000000": "50", "4050a66666666666": "66.59999999999999"}
        self.assertEqual([typed_scalar(v, strings) for v in (None, 0, 50.0, 66.6, "0")],
                         ["null", "number:0", "number:50", "number:66.59999999999999", "string:0"])
        with self.assertRaisesRegex(ValueError, "bit pattern"):
            typed_scalar(math.nextafter(66.6, math.inf), strings)

    def test_each_typed_workload_rejects_producer_rehashed_changes(self):
        expected = load_baseline(BASELINE)["typedReads"]
        verify_typed_fixture(deepcopy(expected), expected)
        deleted = object()
        mutations = [
            (("rotom", 0, "base"), deleted),
            (("scarletRoleMembers", "hidden"), []),
            (("scarletRoleMembers", "primary", 0, "speciesIndex"), -1),
            (("doduo", 0, "sprite"), "changed"),
            (("doduoForms", 0, "ordinal"), False),  # Python considers False equal to integer zero.
            (("neutralizingGas",), list(reversed(expected["neutralizingGas"]))),
            (("swordForecast",), expected["neutralizingGas"][:1]),
        ]
        for path, replacement in mutations:
            with self.subTest(path=path):
                values = deepcopy(expected)
                parent = values
                for key in path[:-1]:
                    parent = parent[key]
                if replacement is deleted:
                    del parent[path[-1]]
                else:
                    parent[path[-1]] = replacement
                digest = hashlib.sha256(encode(values)).hexdigest()
                self.assertNotEqual(digest, hashlib.sha256(encode(expected)).hexdigest())
                with self.assertRaisesRegex(ValueError, path[0]):
                    verify_typed_fixture(values, expected)

    def test_compact_typed_fixture_substitution_fails_before_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            portable = Path(tmp) / "baseline"
            shutil.copytree(BASELINE.parent, portable)
            fixture = portable / "typed-reads.json"
            values = json.loads(fixture.read_bytes())
            values["scarletRoleMembers"]["hidden"] = []
            fixture.write_bytes(encode(values))
            with self.assertRaisesRegex(ValueError, "typed.*checksum"):
                load_baseline(portable / BASELINE.name)

    def test_scoped_findings_exclude_only_the_outside_phase_entries(self):
        definition = {"retainedSchemaV2ScalarFields": {"StoredPokemon": []}}
        preflight = {"code": "row_identity_policy", "entity": "ReviewedInput", "message": "policy", "severity": "info"}
        inputs = [dict(preflight, key="Research/Pokemon.tsv"), dict(preflight, key="Research/Other.tsv")]
        old = dict(preflight, entity="StoredLocation", code="duplicate_stable_key", key="L", severity="warning")
        expected = [dict(inputs[0], phase="preflight", scope="projected", occurrences=1),
                    dict(inputs[1], phase="preflight", scope="outsideProjection", occurrences=1),
                    dict(old, phase="database", scope="outsideProjection", occurrences=2)]
        result = reconcile(expected, inputs, [old], definition)
        self.assertEqual((result["scope"], result["expectedOccurrences"], result["observedOccurrences"]), ("fullLegacy", 4, 3))
        self.assertEqual(result["changes"][0]["candidateOccurrences"], 1)
        self.assertEqual(reconcile(expected, inputs, [], definition, scoped=True),
                         {"scope": "projected", "expectedOccurrences": 1, "observedOccurrences": 1, "changes": []})
        self.assertTrue(reconcile(expected, [], [], definition, scoped=True)["changes"])

    def test_output_checks_symlink_parents_and_protected_stores_before_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            args = Namespace(repository_root=root / "repo", crawlers_root=root / "crawler",
                             legacy_database=root / "legacy/Pokedex.sqlite", baseline_manifest=root / "baseline/manifest.json")
            real = root / "real"
            real.mkdir()
            (root / "link").symlink_to(real, target_is_directory=True)
            personal = root / "fixture"
            personal.mkdir()
            (personal / "UserData.sqlite").touch()
            for denied in (root / "link/output", args.repository_root / "Modules/Resources",
                           args.crawlers_root / "output", args.legacy_database.parent / "sub/output",
                           args.baseline_manifest.parent / "output", personal / "scratch/output",
                           root / "Installed.app/Contents/Resources/output"):
                with self.subTest(denied=denied), self.assertRaises(ValueError):
                    safe_output(Namespace(**vars(args), output_dir=denied))
                self.assertFalse(denied.exists())
            self.assertEqual(safe_output(Namespace(**vars(args), output_dir=real / "output")), real / "output")

    def test_cli_publishes_only_a_pass_and_keeps_the_first_failure(self):
        def run_stages(args, work, report):
            candidate = work / CATALOG_NAME
            candidate.write_bytes(b"candidate")
            if args.output_dir.name == "rejected":
                (work / "native-error.txt").write_text("wrong destination")
                raise ValueError("wrong destination")
            return candidate

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            flags = ["--repository-root", str(root / "repo"), "--crawlers-root", str(root / "crawlers"),
                     "--baseline-manifest", str(root / "baseline/manifest.json"),
                     "--legacy-database", str(root / "legacy/Pokedex.sqlite"), "--tool", str(root / "tool")]
            with patch("Scripts.pokemon_reference_verification.verify", side_effect=run_stages), redirect_stderr(io.StringIO()):
                accepted = root / "accepted"
                self.assertEqual(main([*flags, "--output-dir", str(accepted)]), 0)
                self.assertEqual({p.name for p in accepted.iterdir()}, {CATALOG_NAME, "verification.json"})
                self.assertTrue(json.loads((accepted / "verification.json").read_bytes())["passed"])
                rejected = root / "rejected"
                self.assertNotEqual(main([*flags, "--output-dir", str(rejected)]), 0)
                previous = (rejected / "verification.json").read_bytes()
                self.assertEqual(json.loads(previous), {"passed": False, "error": "wrong destination"})
                self.assertFalse((rejected / CATALOG_NAME).exists())
                self.assertEqual((rejected / "diagnostics/stages/native-error.txt").read_text(), "wrong destination")
                self.assertNotEqual(main([*flags, "--output-dir", str(rejected)]), 0)
                self.assertEqual((rejected / "verification.json").read_bytes(), previous)

    def test_cli_forwards_stage_exit_codes_and_retains_the_full_log(self):
        repo = BASELINE.parents[3]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            crawler = root / "crawler"
            crawler.mkdir()
            legacy = root / "legacy/Pokedex.sqlite"
            legacy.parent.mkdir()
            legacy.write_bytes(b"stage fixture")
            # Supply the captured crawler revision without a network checkout.
            git = root / "git"
            git.write_text('#!/bin/sh\n[ "$3" = rev-parse ] && [ "$4" = HEAD ] || exit 1\necho "$TEST_REVISION"\n')
            git.chmod(0o755)
            tool = root / "DatabasePipeline"
            header = "stage diagnostic header " + "x" * 4096
            detail = "cannot open the staged input"
            tool.write_text(f'#!/bin/sh\necho "{header}"\necho "{detail}" >&2\nexit "$TEST_STAGE_STATUS"\n')
            tool.chmod(0o755)
            environment = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                               TEST_REVISION=json.loads(BASELINE.read_bytes())["crawlerRevision"])
            for code in (2, 3, 4):
                with self.subTest(code=code):
                    output = root / f"failure-{code}"
                    result = subprocess.run(
                        [sys.executable, "-I", "-B", str(repo / "Scripts/pokemon_reference_verification.py"),
                         "--repository-root", str(repo), "--crawlers-root", str(crawler),
                         "--baseline-manifest", str(BASELINE), "--legacy-database", str(legacy),
                         "--tool", str(tool), "--output-dir", str(output)],
                        env=dict(environment, TEST_STAGE_STATUS=str(code)), capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, code)
                    report = json.loads((output / "verification.json").read_bytes())
                    self.assertFalse(report["passed"])
                    self.assertIn(f"inspect-legacy-reference exited {code}", report["error"])
                    self.assertIn(detail, report["error"])
                    self.assertIn(report["error"], result.stderr)
                    self.assertNotIn("stage diagnostic header", report["error"])
                    log = output / "diagnostics/inspect-legacy-reference.log"
                    self.assertEqual(log.read_text(), f"{header}\n{detail}\n")
                    self.assertFalse((output / CATALOG_NAME).exists())


class ScopedProjectionTests(unittest.TestCase):
    """A hand-enumerated two-form projection has fixed expectations for both readers."""

    def setUp(self):
        self.definition = {
            "families": ["dataset", "pokemon", "formsAndStats", "pokedexNumbers", "abilities"],
            "datasetIndex": {"scarlet": 35},
            "retainedSchemaV2ScalarFields": {
                "StoredAbility": ["z_name", "z_scarlet"], "StoredPokemon": ["z_game", "z_index", "z_name"],
                "StoredPokemonForm": ["z_game", "z_index", "z_formIndex", "z_name"], "StoredStats": ["z_hp"],
                "StoredPokedexNumbers": ["z_national", "z_newSinnoh"],
            },
        }
        parent = {"z_game": "string:scarlet", "z_index": "number:479"}
        self.rows = {
            "StoredAbility": [(name, {"z_name": "string:" + name, "z_scarlet": "null"}, {})
                              for name in ("Levitate", "Flash Fire", "Unused")],
            "StoredPokemon": [("p", dict(parent, z_name="string:Rotom", i_gameIndex="number:35"),
                               {"z_forms": ["f1", "f0"], "z_pokedexNumbers": ["d"]})],
            "StoredPokedexNumbers": [("d", {"z_national": "number:479", "z_newSinnoh": "number:-1"}, {"z_pokemon": ["p"]})],
            "StoredPokemonForm": [],
            "StoredStats": [],
        }
        for i, (name, hp, ev, primary, secondary, hidden) in enumerate([
                ("Rotom", 10, 1, ["Levitate"], [], ["Flash Fire"]), ("Heat Rotom", 40, 0, [], ["Flash Fire"], [])]):
            form = "f" + str(i)
            attrs = dict(parent, z_formIndex="number:" + str(i), z_name="string:" + name)
            rels = {"z_pokemon": ["p"], "z_baseStats": [form + "b"], "z_evYield": [form + "e"],
                    "z_primaryAbility": primary, "z_secondaryAbility": secondary, "z_hiddenAbility": hidden}
            self.rows["StoredPokemonForm"].append((form, attrs, rels))
            for key, value in ((form + "b", hp), (form + "e", ev)):
                self.rows["StoredStats"].append((key, {"z_hp": "number:" + str(value)}, {}))
        self.frozen = project(self.definition, self.rows.__getitem__)
        self.assertEqual(self.frozen["total"], {
            "records": {"count": 15, "sha256": "fc31a25e2e6a6219e4a7e4ce8a50fe91261117966eed8265caceaca12311f01d"},
            "relationships": {"count": 15, "sha256": "533d2153f3d0b8bb39097edf806167387fb9ff5b908751f01ebf47bf4513b031"},
        })

    def differences(self, rows):
        return compare_metrics(project(self.definition, rows.__getitem__), self.frozen)

    def test_permuted_storage_rows_and_membership_have_identical_projection(self):
        for rows in self.rows.values():
            rows.reverse()
        self.rows["StoredPokemon"][0][2]["z_forms"].reverse()
        self.assertEqual(self.differences(self.rows), [])

    def test_deleting_an_unreferenced_ability_changes_records_and_global_scope(self):
        self.rows["StoredAbility"].pop()
        differences = {tuple(r["scope"]): r for r in self.differences(self.rows)}
        global_count = differences["byFamilyAndDataset", "abilities", "global", "records"]
        self.assertEqual((global_count["expected"]["count"], global_count["observed"]["count"]), (3, 2))
        self.assertIn(("byDataset", "scarlet", "records"), differences)
        self.assertNotIn(("total", "relationships"), differences)

    def test_shared_wrong_dex_number_fails_each_candidate_against_frozen_values(self):
        native, legacy = deepcopy(self.rows), deepcopy(self.rows)
        for candidate in (native, legacy):
            candidate["StoredPokedexNumbers"][0][1]["z_newSinnoh"] = "number:0"
        self.assertEqual(project(self.definition, native.__getitem__), project(self.definition, legacy.__getitem__))
        for candidate in (native, legacy):
            changes = {tuple(r["scope"]): r for r in self.differences(candidate)}
            self.assertEqual(set(changes), {("total", "records"), ("byFamily", "pokedexNumbers", "records"),
                                            ("byDataset", "scarlet", "records"),
                                            ("byFamilyAndDataset", "pokedexNumbers", "scarlet", "records")})
            self.assertNotEqual(changes["total", "records"]["expected"]["sha256"],
                                changes["total", "records"]["observed"]["sha256"])

    def test_reordering_forms_changes_semantic_order_and_relationships(self):
        first, second = self.rows["StoredPokemonForm"]
        first[1]["z_formIndex"], second[1]["z_formIndex"] = second[1]["z_formIndex"], first[1]["z_formIndex"]
        scopes = [r["scope"] for r in self.differences(self.rows)]
        self.assertIn(["byFamily", "pokemon", "relationships"], scopes)
        self.assertIn(["byFamily", "formsAndStats", "records"], scopes)

    def test_swapping_stat_roles_and_ability_slots_preserves_counts_but_changes_values(self):
        edges = self.rows["StoredPokemonForm"][0][2]
        edges["z_baseStats"], edges["z_evYield"] = edges["z_evYield"], edges["z_baseStats"]
        edges["z_primaryAbility"], edges["z_hiddenAbility"] = edges["z_hiddenAbility"], edges["z_primaryAbility"]
        differences = self.differences(self.rows)
        scopes = [r["scope"] for r in differences]
        self.assertIn(["byFamilyAndDataset", "formsAndStats", "scarlet", "records"], scopes)
        self.assertIn(["byFamilyAndDataset", "abilities", "scarlet", "relationships"], scopes)
        self.assertTrue(all(r["expected"]["count"] == r["observed"]["count"] for r in differences))

    def test_failed_digest_preserves_underlying_old_and_new_record(self):
        changed = deepcopy(self.rows)
        changed["StoredPokedexNumbers"][0][1]["z_national"] = "number:480"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for entity, records in self.rows.items():
                with (root / (entity + ".jsonl")).open("w") as stream:
                    for key, attrs, edges in records:
                        row = {"key": key, "attributes": [{"name": k, "value": v} for k, v in attrs.items()],
                               "relationships": [{"name": k, "targetKeys": v} for k, v in edges.items()]}
                        stream.write(json.dumps(row) + "\n")
            native = Namespace(records=changed.__getitem__)
            self.assertEqual(record_differences(root, self.definition, native, self.differences(changed)), 1)
            self.assertEqual(json.loads((root / "legacy-native-differences.jsonl").read_bytes()), {
                "identity": ["pokedexNumbers", "scarlet", "records", ["scarlet", 479]],
                "legacy": {"national": 479, "newSinnoh": None}, "native": {"national": 480, "newSinnoh": None},
            })
