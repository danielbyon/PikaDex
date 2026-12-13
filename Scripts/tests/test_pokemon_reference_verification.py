"""Regression coverage for the frozen Pokémon reference projection."""

import base64
import hashlib
import io
import json
import math
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from Scripts.move_reference_projection import FAMILIES, MOVE_INPUT_PREFIXES, MOVE_INPUTS, native_move_rows
from Scripts.pokemon_reference_native import native_schema
from Scripts.tests.fixtures.reference_database import create_reference_database
from Scripts.pokemon_reference_projection import (
    COEXISTENCE_FAMILIES, COEXISTENCE_RELATIONSHIPS, COEXISTENCE_SCALAR_FIELDS,
    Projection, encode, finding_changes, project, project_catalog_coexistence, typed_scalar,
)
from Scripts.pokemon_reference_verification import (
    CATALOG_NAME, COEXISTENCE_TYPED_READBACK_FIELDS, PAIR_FILE_NAME, PAIR_VALIDATION_FILE_NAME,
    catalog_coexistence_scope,
    catalog_pair_manifest, companion_path,
    compare_metrics, coexistence_companion_path, legacy_generation_id, load_baseline,
    load_coexistence_baseline, load_move_baseline, main, move_metrics, pair_validation_inputs,
    pair_validation_record, reconcile, record_differences, safe_output, stream_differences,
    coexistence_typed_readback_record, verify_typed_fixture,
)

BASELINE = Path(__file__).resolve().parents[1] / "DataPipeline/PokemonReferenceBaseline/projection-manifest.json"
COEXISTENCE_BASELINE = Path(__file__).resolve().parents[1] / "DataPipeline/CatalogCoexistenceBaseline/projection-manifest.json"
FIXTURE_GENERATION_ID = "fixture-generation"


def make_coexistence_readback_fixture():
    return {field: None for field in COEXISTENCE_TYPED_READBACK_FIELDS}


def write_legacy_fixture(path, generation_id="legacy-store-generation"):
    """Write the Core Data metadata shape needed to bind a temporary pair fixture."""
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE Z_METADATA (Z_VERSION INTEGER PRIMARY KEY, Z_UUID TEXT, Z_PLIST BLOB)")
        db.execute(
            "INSERT INTO Z_METADATA VALUES (?, ?, ?)",
            (1, generation_id, plistlib.dumps({"NSStoreUUID": generation_id}, fmt=plistlib.FMT_BINARY)),
        )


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

    def test_coexistence_companion_binds_both_prior_projections(self):
        original = load_baseline(BASELINE)
        moves = load_move_baseline(companion_path(BASELINE), original)
        coexistence = load_coexistence_baseline(COEXISTENCE_BASELINE, original, moves)
        self.assertEqual(coexistence["manifest"]["baselineManifestSHA256"], original["manifest"]["baselineManifestSHA256"])
        self.assertEqual(coexistence["manifest"]["previousProjectionSHA256"],
                         "6ed53534a04fdc8584c98b5069e88aad281b2d1dddcae537a222265083aae322")
        self.assertEqual(coexistence["definition"]["families"], list(COEXISTENCE_FAMILIES))
        self.assertEqual(coexistence["manifest"]["metrics"]["total"]["records"]["count"], 107838)
        self.assertEqual(coexistence["manifest"]["metrics"]["total"]["relationships"]["count"], 195115)
        report_scope = catalog_coexistence_scope(coexistence)
        self.assertEqual(set(report_scope), {
            "scope", "projectionVersion", "baselineManifestSHA256", "expected", "legacy", "native", "findings",
        })
        projected = [entry for entry in coexistence["findings"]["entries"] if entry["scope"] == "projected"]
        self.assertEqual(sum(entry["occurrences"] for entry in projected), 258)

    def test_pair_json_contract_uses_exact_fields_and_canonical_section_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "Pokedex.sqlite"
            native = root / CATALOG_NAME
            legacy.write_bytes(b"legacy-candidate")
            native.write_bytes(b"native-candidate")
            descriptor = catalog_pair_manifest(
                legacy, native, "legacy-store-generation", "reviewed-input-identity"
            )
            self.assertEqual(set(descriptor), {"format", "schemaVersion", "generationID", "inputIdentity", "artifacts"})
            self.assertEqual(set(descriptor["artifacts"]), {"legacy", "native"})
            self.assertEqual(set(descriptor["artifacts"]["legacy"]),
                             {"fileName", "format", "sha256", "bytes", "generationID"})
            self.assertEqual(set(descriptor["artifacts"]["native"]),
                             {"fileName", "format", "schemaVersion", "scope", "sha256", "bytes", "generationID"})
            self.assertEqual(descriptor["artifacts"]["legacy"]["generationID"], "legacy-store-generation")
            self.assertNotEqual(descriptor["inputIdentity"], descriptor["generationID"])

            scope = {
                "legacy": {"projection": {"total": {"records": {"count": 1, "sha256": "é"}}},
                           "differences": [], "findings": {"changes": []}},
                "native": {"projection": {"total": {"records": {"count": 0, "sha256": ""}}},
                           "differences": [], "findings": {"changes": []}},
                "findings": {"legacy": {"changes": []}, "native": {"changes": []}},
            }
            report = {
                "originalProjection": scope,
                "moveReference": scope,
                "catalogCoexistence": scope,
            }
            sections = pair_validation_inputs(report)
            self.assertEqual(set(sections), {"legacy", "native"})
            for side in sections:
                self.assertEqual(set(sections[side]), {"pokemonReference", "moveReference", "catalogCoexistence"})
                for name in sections[side]:
                    self.assertEqual(set(sections[side][name]), {"projection", "differences", "findings"})
            descriptor_bytes = encode(descriptor)
            report_bytes = b'{"passed":true}\n'
            pair_sha = hashlib.sha256(descriptor_bytes).hexdigest()
            values = pair_validation_record(
                {"passed": True, "pairValidationInputs": sections,
                 "catalogPair": {"generationID": "legacy-store-generation",
                                 "inputIdentity": "reviewed-input-identity", "descriptorSha256": pair_sha}},
                descriptor_bytes, report_bytes
            )
            self.assertEqual(set(values), {
                "schemaVersion", "status", "generationID", "inputIdentity", "pairDescriptorSha256",
                "legacyValidationSha256", "nativeValidationSha256", "semanticReportSha256",
            })
            self.assertEqual(values["schemaVersion"], 1)
            self.assertEqual(values["status"], "passed")
            self.assertEqual(values["generationID"], "legacy-store-generation")
            self.assertEqual(values["inputIdentity"], "reviewed-input-identity")
            self.assertEqual(values["pairDescriptorSha256"], hashlib.sha256(descriptor_bytes).hexdigest())
            self.assertEqual(values["semanticReportSha256"], hashlib.sha256(report_bytes).hexdigest())
            self.assertEqual(values["legacyValidationSha256"], hashlib.sha256(encode(sections["legacy"])).hexdigest())
            self.assertFalse(encode(sections["legacy"]).endswith(b"\n"))
            self.assertIn("é".encode(), encode(sections["legacy"]))

    def test_legacy_generation_id_uses_read_only_core_data_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Pokedex.sqlite"
            command = ["/usr/bin/osascript", "-l", "JavaScript", "-", str(path.resolve())]
            result = subprocess.CompletedProcess(command, 0, stdout="uuid-73\n", stderr="")
            with patch("Scripts.pokemon_reference_verification.subprocess.run", return_value=result) as run:
                self.assertEqual(legacy_generation_id(path), "uuid-73")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], command)
            self.assertIn("$.NSReadOnlyPersistentStoreOption", run.call_args.kwargs["input"])
            self.assertTrue(run.call_args.kwargs["check"])

    def test_legacy_generation_id_rejects_missing_or_unreadable_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Pokedex.sqlite"
            command = ["/usr/bin/osascript", "-l", "JavaScript", "-", str(path.resolve())]
            empty = subprocess.CompletedProcess(command, 0, stdout=" \n", stderr="")
            with patch("Scripts.pokemon_reference_verification.subprocess.run", return_value=empty):
                with self.assertRaisesRegex(ValueError, "no NSStoreUUID generation ID"):
                    legacy_generation_id(path)
            failed = subprocess.CalledProcessError(1, command, stderr="store could not be opened")
            with patch("Scripts.pokemon_reference_verification.subprocess.run", side_effect=failed):
                with self.assertRaisesRegex(ValueError, "store could not be opened"):
                    legacy_generation_id(path)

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

    def test_coexistence_typed_readback_binding_requires_success_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            typed_error = work / "typed-error.json"
            readback_path = work / "coexistence-typed-reads.json"
            readback = make_coexistence_readback_fixture()
            readback.update(locations=[{"name": "Pallet Town"}], items=[{"name": "Potion"}])
            readback_path.write_bytes(encode(readback))

            record = coexistence_typed_readback_record(work, typed_error, "legacy-sha", "native-sha")
            self.assertEqual(record["typedReads"], readback)
            self.assertEqual(
                record["typedReadBinding"],
                {
                    "legacySHA256": "legacy-sha",
                    "nativeSHA256": "native-sha",
                    "valuesSHA256": hashlib.sha256(encode(readback)).hexdigest(),
                },
            )

            incomplete = dict(readback)
            incomplete.pop("bagDetailsForBerryItem")
            readback_path.write_bytes(encode(incomplete))
            with self.assertRaisesRegex(ValueError, "missing or unexpected fields"):
                coexistence_typed_readback_record(work, typed_error, "legacy-sha", "native-sha")

            readback_path.unlink()
            with self.assertRaisesRegex(ValueError, "coexistence-typed-reads.json"):
                coexistence_typed_readback_record(work, typed_error, "legacy-sha", "native-sha")

            typed_error.write_bytes(encode({"error": "typed query failed"}))
            self.assertIsNone(
                coexistence_typed_readback_record(work, typed_error, "legacy-sha", "native-sha")
            )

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
                           args.baseline_manifest.parent / "output", companion_path(args.baseline_manifest).parent / "output",
                           personal / "scratch/output",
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
            report["pairValidationInputs"] = {"legacy": {}, "native": {}}
            descriptor = {
                "format": "PokedexCatalogPair", "schemaVersion": 1,
                "generationID": "legacy-store-generation", "inputIdentity": "reviewed-input-identity",
                "artifacts": {
                    "legacy": {"fileName": "Pokedex.sqlite", "format": "CoreData", "sha256": "a" * 64,
                               "bytes": 17, "generationID": "legacy-store-generation"},
                    "native": {"fileName": CATALOG_NAME, "format": "PokemonReference", "schemaVersion": 3,
                               "scope": "fixture", "sha256": "b" * 64, "bytes": 9,
                               "generationID": "legacy-store-generation"},
                },
            }
            descriptor_bytes = encode(descriptor)
            (work / PAIR_FILE_NAME).write_bytes(descriptor_bytes)
            report["catalogPair"] = {
                "generationID": "legacy-store-generation",
                "inputIdentity": "reviewed-input-identity",
                "descriptorSha256": hashlib.sha256(descriptor_bytes).hexdigest(),
            }
            return candidate

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            flags = ["--repository-root", str(root / "repo"), "--crawlers-root", str(root / "crawlers"),
                     "--baseline-manifest", str(root / "baseline/manifest.json"),
                     "--legacy-database", str(root / "legacy/Pokedex.sqlite"), "--tool", str(root / "tool")]
            with patch("Scripts.pokemon_reference_verification.verify", side_effect=run_stages), redirect_stderr(io.StringIO()):
                accepted = root / "accepted"
                self.assertEqual(main([*flags, "--output-dir", str(accepted)]), 0)
                self.assertEqual({p.name for p in accepted.iterdir()},
                                 {CATALOG_NAME, "verification.json", PAIR_FILE_NAME, PAIR_VALIDATION_FILE_NAME})
                semantic_bytes = (accepted / "verification.json").read_bytes()
                descriptor_bytes = (accepted / PAIR_FILE_NAME).read_bytes()
                validation = json.loads((accepted / PAIR_VALIDATION_FILE_NAME).read_bytes())
                report = json.loads(semantic_bytes)
                self.assertEqual(set(validation), {
                    "schemaVersion", "status", "generationID", "inputIdentity", "pairDescriptorSha256",
                    "legacyValidationSha256", "nativeValidationSha256", "semanticReportSha256",
                })
                self.assertEqual(set(report["catalogPair"]), {"generationID", "inputIdentity", "descriptorSha256"})
                self.assertEqual(report["catalogPair"]["descriptorSha256"],
                                 hashlib.sha256(descriptor_bytes).hexdigest())
                self.assertTrue(report["passed"])
                self.assertEqual(validation["schemaVersion"], 1)
                self.assertEqual(validation["status"], "passed")
                self.assertEqual(validation["pairDescriptorSha256"], hashlib.sha256(descriptor_bytes).hexdigest())
                self.assertEqual(validation["semanticReportSha256"], hashlib.sha256(semantic_bytes).hexdigest())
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
            write_legacy_fixture(legacy)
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


class CatalogCoexistenceProjectionTests(unittest.TestCase):
    def setUp(self):
        self.definition = {
            "datasetIndex": {"sword": 30},
            "semanticScalarFields": COEXISTENCE_SCALAR_FIELDS,
        }

        def record(entity, key, relationships):
            values = {field: "null" for field in COEXISTENCE_SCALAR_FIELDS[entity]}
            if "z_game" in values:
                values["z_game"] = "string:sword"
            if "i_gameIndex" in values:
                values["i_gameIndex"] = "number:30"
            if "i_nameIndex" in values:
                values["i_nameIndex"] = "number:0"
            return key, values, relationships

        self.rows = {
            "StoredLocation": [record("StoredLocation", "location-key", {
                "locationPokemon": ["encounter-key"], "z_maps": ["map-key", "map-key"],
            })],
            "StoredLocationMap": [record("StoredLocationMap", "map-key", {"z_location": ["location-key"]})] * 2,
            "StoredLocationPokemon": [record("StoredLocationPokemon", "encounter-key", {
                "z_location": ["location-key"], "z_pokemon": [],
            })],
            "StoredItem": [record("StoredItem", "item-key", {"bagInfo": ["bag-key"], "berryInfo": ["berry-key"]})],
            "StoredBagItemInfo": [record("StoredBagItemInfo", "bag-key", {"z_item": ["item-key"]})],
            "StoredBerryItemInfo": [record("StoredBerryItemInfo", "berry-key", {"z_item": ["item-key"]})],
        }

    def test_duplicate_stable_keys_keep_each_record_and_relationship_order(self):
        expected = project_catalog_coexistence(self.definition, self.rows.__getitem__)
        map_metrics = expected["byFamilyAndDataset"]["maps"]["sword"]
        self.assertEqual(map_metrics["records"]["count"], 2)
        self.assertEqual(map_metrics["relationships"]["count"], 2)
        self.assertEqual(expected["byFamilyAndDataset"]["locations"]["sword"]["relationships"]["count"], 2)

        self.rows["StoredLocationMap"].reverse()
        self.assertEqual(project_catalog_coexistence(self.definition, self.rows.__getitem__), expected)
        self.rows["StoredLocationMap"].pop()
        self.assertTrue(compare_metrics(project_catalog_coexistence(self.definition, self.rows.__getitem__), expected))

    def test_disappeared_coexistence_finding_fails_reconciliation(self):
        finding = {
            "code": "duplicate_stable_key", "entity": "StoredLocationMap", "key": "map-key",
            "message": "Found 2 records with the same stable key", "severity": "warning",
        }
        expected = [dict(finding, phase="database", scope="projected", occurrences=1)]
        definition = {"retainedSchemaV2ScalarFields": {}, "semanticScalarFields": COEXISTENCE_SCALAR_FIELDS}
        result = reconcile(expected, [], [], definition, scoped=True, inputs=set(), prefixes=())
        self.assertEqual(result["expectedOccurrences"], 1)
        self.assertEqual(result["observedOccurrences"], 0)
        self.assertEqual(result["changes"][0]["candidateOccurrences"], 0)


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


class MoveProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = load_baseline(BASELINE)
        cls.moves = load_move_baseline(companion_path(BASELINE), cls.baseline)

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        create_reference_database(self.db, "fixture", version=3, generation_id=FIXTURE_GENERATION_ID)
        self.definition = dict(self.moves["definition"], datasetIndex={"sword": 30, "national": 37})
        self.db.executemany("INSERT INTO dataset VALUES (?,?)", self.definition["datasetIndex"].items())

    def seed(self):
        self.db.executescript("""
            INSERT INTO pokemon VALUES
                (2,'sword',866,'Mr. Rime','mr-rime',8,'Ice','Psychic',45,'Medium',NULL,'','','',1,''),
                (1,'national',866,'Mr. Rime','mr-rime',8,'Ice','Psychic',45,'Medium',NULL,'','','',1,'');
            INSERT INTO pokemonForm VALUES
                (7,1,0,'Mr. Rime','','','','Ice','Psychic',0,0,'',0,0),
                (9,2,0,'Mr. Rime','','','','Ice','Psychic',0,0,'',0,0);
            INSERT INTO move VALUES
                (5,'sword',58,'Ice Beam','ice-beam','Ice','special',1,100,90,10,16,0,'Ice','one',0,1,1,1,1,1,'',''),
                (4,'national',58,'Ice Beam','ice-beam','Ice','special',1,100,90,10,16,0,'Ice','one',0,1,1,1,1,1,'','');
            INSERT INTO machine VALUES (8,'sword',2,5,5);
            INSERT INTO item VALUES
                (14,'national',1,'Ice Stone','ice-stone',4,'ice-stone',0,'','',NULL);
            INSERT INTO learnsetEntry VALUES (20,'national','Machine',0,7,4,8), (12,'national','Breeding',0,7,4,NULL);
            INSERT INTO learnsetFather VALUES (12,2), (12,1);
            INSERT INTO evolution VALUES
                (3,'national','Mr. Mime',7,7,'useItem','',NULL,NULL,'region','Hisui',NULL,NULL,NULL,'national','Ice Stone'),
                (4,'national','Mr. Mime',7,7,'levelUpKnowingMove','',NULL,NULL,NULL,NULL,4,NULL,NULL,NULL,NULL);
            INSERT INTO formEvolution VALUES (7,3);
        """)

    def test_schema_rejects_stale_metadata_history_foreign_keys_and_ddl_drift(self):
        native_schema(self.db, "fixture", FIXTURE_GENERATION_ID)
        for sql, error in (
                ("DELETE FROM grdb_migrations WHERE identifier='native-reference-v1'", "migration"),
                ("UPDATE catalogMetadata SET inputIdentity='substitute'", "metadata"),
                ("DROP INDEX learnsetByMachine", "tables, indexes or constraints"),
                ("CREATE INDEX extra ON move(name)", "tables, indexes or constraints")):
            with self.subTest(sql=sql):
                self.db.execute("SAVEPOINT drift")
                self.db.execute(sql)
                with self.assertRaisesRegex(ValueError, error):
                    native_schema(self.db, "fixture", FIXTURE_GENERATION_ID)
                self.db.execute("ROLLBACK TO drift")
                self.db.execute("RELEASE drift")
        self.db.commit()
        self.db.execute("PRAGMA foreign_keys=OFF")
        self.db.execute("INSERT INTO learnsetFather VALUES (999,999)")
        with self.assertRaisesRegex(ValueError, "foreign-key"):
            native_schema(self.db, "fixture", FIXTURE_GENERATION_ID)
        old = sqlite3.connect(":memory:")
        self.addCleanup(old.close)
        create_reference_database(old, "fixture", version=1)
        with self.assertRaisesRegex(ValueError, "metadata"):
            native_schema(old, "fixture", FIXTURE_GENERATION_ID)

    def test_schema_rejects_reversed_migration_history(self):
        self.db.executescript("""
            DELETE FROM grdb_migrations;
            INSERT INTO grdb_migrations VALUES ('native-reference-v3'), ('native-reference-v2'), ('native-reference-v1');
        """)
        with self.assertRaisesRegex(ValueError, "native migration history"):
            native_schema(self.db, "fixture", FIXTURE_GENERATION_ID)

    def test_schema_excludes_sqlite_statistics_and_detects_sqlite_named_user_index(self):
        pristine = native_schema(self.db, "fixture", FIXTURE_GENERATION_ID)
        self.db.execute("ANALYZE")
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_stat1'").fetchone())
        self.assertEqual(native_schema(self.db, "fixture", FIXTURE_GENERATION_ID), pristine)
        self.db.execute("CREATE INDEX sqliteReviewIndex ON move(moveIndex)")
        with self.assertRaisesRegex(ValueError, "tables, indexes or constraints"):
            native_schema(self.db, "fixture", FIXTURE_GENERATION_ID)

    def test_permuted_ids_preserve_projection_and_valid_evolution_swap_changes_only_relationships(self):
        self.seed()

        def project_database():
            self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
            return move_metrics(None, self.definition, native_move_rows(self.db, self.definition))

        original = project_database()
        # Swap each pair together with its incoming references. A spare ID keeps unique keys distinct.
        with self.db:
            self.db.execute("PRAGMA defer_foreign_keys=ON")
            for table, first, second, references in (
                ("pokemon", 1, 2, [("pokemonForm", "pokemonID"), ("learnsetFather", "pokemonID")]),
                ("pokemonForm", 7, 9, [("learnsetEntry", "formID"), ("evolution", "fromFormID"),
                                       ("evolution", "toFormID"), ("formEvolution", "formID")]),
                ("move", 4, 5, [("machine", "moveID"), ("learnsetEntry", "moveID"), ("evolution", "moveID")]),
                ("learnsetEntry", 12, 20, [("learnsetFather", "entryID")]),
                ("evolution", 3, 4, [("formEvolution", "evolutionID")]),
            ):
                for old, new in ((first, -1), (second, first), (-1, second)):
                    updated = self.db.execute(f"UPDATE {table} SET id=? WHERE id=?", (new, old))
                    self.assertEqual(updated.rowcount, 1, table)
                    for owner, column in references:
                        self.db.execute(f"UPDATE {owner} SET {column}=? WHERE {column}=?", (new, old))
        self.assertEqual(project_database(), original)

        with self.db:
            swapped = self.db.execute("""
                UPDATE formEvolution SET evolutionID=(SELECT id FROM evolution WHERE methodName='levelUpKnowingMove')
                WHERE evolutionID=(SELECT id FROM evolution WHERE methodName='useItem')
            """)
            self.assertEqual(swapped.rowcount, 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM formEvolution").fetchone()[0], 1)
        changes = compare_metrics(project_database(), original)
        self.assertEqual({tuple(change["scope"]) for change in changes}, {
            ("total", "relationships"), ("byFamily", "evolutions", "relationships"),
            ("byDataset", "national", "relationships"), ("byFamilyAndDataset", "evolutions", "national", "relationships"),
        })
        for change in changes:
            self.assertEqual(change["expected"]["count"], change["observed"]["count"])
            self.assertNotEqual(change["expected"]["sha256"], change["observed"]["sha256"])

    def test_readback_preserves_source_game_fathers_and_independent_evolution_membership(self):
        self.seed()
        rows = list(native_move_rows(self.db, self.definition))
        def key(entity, *parts):
            return entity + ":" + ".".join(base64.b64encode(p.encode()).decode() for p in parts)
        species = [key("StoredPokemon", "string:" + game, "number:866") for game in ("national", "sword")]
        national_move = key("StoredMove", "string:national", "number:58", "string:Ice Beam")
        sword_move = key("StoredMove", "string:sword", "number:58", "string:Ice Beam")
        sword_machine = key("StoredMachine", "string:sword", "number:2", "number:5")
        entries = {attrs["z_learnsetType"]: (k, rels) for entity, k, attrs, rels in rows if entity == "StoredLearnsetEntry"}
        self.assertEqual(entries["string:Machine"][1]["z_machine"], [sword_machine])
        self.assertEqual(entries["string:Machine"][1]["z_move"], [national_move])
        self.assertEqual(entries["string:Breeding"][1]["z_fathers"], sorted(species))
        self.assertEqual(entries["string:Machine"][1]["z_fathers"], [])
        self.assertEqual(next(r for e, _, _, r in rows if e == "StoredMachine")["z_move"], [sword_move])
        forms = {a["z_game"]: r for e, _, a, r in rows if e == "StoredPokemonForm"}
        self.assertEqual(forms["string:sword"], {"z_learnsetEntries": [], "z_evolutions": []})
        self.assertCountEqual(forms["string:national"]["z_learnsetEntries"], [k for k, _ in entries.values()])
        evolution = {a["z_methodName"]: (k, a, r) for e, k, a, r in rows if e == "StoredEvolution"}
        k, attrs, edges = evolution["string:useItem"]
        self.assertEqual(forms["string:national"]["z_evolutions"], [k])
        self.assertEqual((attrs["z_conditionData"], attrs["z_conditionData2"]), ("null", "string:Hisui"))
        self.assertEqual(edges["item"], [key("StoredItem", "string:national", "string:Ice Stone")])
        self.assertEqual(evolution["string:levelUpKnowingMove"][2]["move"], [national_move])
        metrics = move_metrics(None, self.definition, rows)
        self.assertEqual(metrics["total"]["records"]["count"], 7)
        self.assertEqual(metrics["total"]["relationships"]["count"], 11)

    def test_both_writers_with_same_wrong_move_fail_independent_bytes(self):
        self.seed()
        native_key = "StoredMove:c3RyaW5nOnN3b3Jk.bnVtYmVyOjU4.c3RyaW5nOkljZSBCZWFt"
        fields = {"z_accuracy": "number:100", "z_bulbapediaURL": "string:", "z_canonicalName": "string:ice-beam",
                  "z_category": "string:special", "z_game": "string:sword", "z_generationIntroduced": "number:1",
                  "z_index": "number:58", "z_maxPP": "number:16", "z_moveDescription": "string:Ice",
                  "z_name": "string:Ice Beam", "z_pokemonDBURL": "string:", "z_power": "number:90",
                  "z_pp": "number:10", "z_priority": "number:0", "z_targetDescription": "string:one",
                  "z_targetSelf": "number:0", "z_type": "string:Ice"}
        for target in ("Ally1", "Ally2", "Enemy1", "Enemy2", "Enemy3"):
            fields["z_target" + target] = "number:1"
        def metric(value):
            line = encode(["moves", "sword", native_key, value]) + b"\n"
            return {"count": 1, "sha256": hashlib.sha256(line).hexdigest()}
        def bucket(rows):
            return move_metrics(None, self.definition, rows)["byFamilyAndDataset"]["moves"]["sword"]
        good = bucket(native_move_rows(self.db, self.definition))
        self.assertEqual(good, {"records": metric(fields), "relationships": metric({})})
        self.db.execute("UPDATE move SET power=0 WHERE dataset='sword'")
        legacy = [("StoredMove", native_key, dict(fields, i_gameIndex="number:30", z_power="number:0"), {})]
        for observed in (bucket(legacy), bucket(native_move_rows(self.db, self.definition))):
            self.assertNotEqual(observed["records"], metric(fields))
            self.assertEqual(observed["relationships"], metric({}))
        legacy[0][2]["i_gameIndex"] = "number:37"
        with self.assertRaisesRegex(ValueError, "database index"):
            bucket(legacy)
        with self.assertRaisesRegex(ValueError, "persisted values"):
            bucket([("StoredMove", "wrong", dict(fields, i_gameIndex="number:30"), {})])

    def test_spilled_streams_match_hand_ordered_bytes_at_every_level(self):
        first = b'["learnsets","red","owner",{}]\n'
        second = b'["moves","blue","a",{}]\n'
        third = b'["moves","red","z",{}]\n'
        relation = b'["learnsets","red","owner",{"z_fathers":[]}]\n'
        def digest(*lines):
            return {"sha256": hashlib.sha256(b"".join(lines)).hexdigest(), "count": len(lines)}
        with tempfile.TemporaryDirectory() as tmp, Projection(["moves", "learnsets"], ["red", "blue"], tmp, run_bytes=1) as out:
            out.emit("moves", "red", "records", "z", {})
            out.emit("learnsets", "red", "relationships", "owner", {"z_fathers": []})
            out.emit("learnsets", "red", "records", "owner", {})
            out.emit("moves", "blue", "records", "a", {})
            metrics = out.metrics()
        self.assertEqual(metrics["total"], {"records": digest(first, second, third), "relationships": digest(relation)})
        self.assertEqual(metrics["byFamily"]["moves"], {"records": digest(second, third), "relationships": digest()})
        self.assertEqual(metrics["byDataset"]["red"], {"records": digest(first, third), "relationships": digest(relation)})
        self.assertEqual(metrics["byFamilyAndDataset"]["learnsets"]["red"], {"records": digest(first), "relationships": digest(relation)})
        self.assertEqual(metrics["byFamilyAndDataset"]["moves"]["global"], {"records": digest(), "relationships": digest()})

    def test_duplicate_identity_across_many_runs_and_bounded_row_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with Projection(["moves"], ["red"], root, run_bytes=1) as projection:
                for number in range(72):
                    projection.emit("moves", "red", "records", number, "valid")
                projection.emit("moves", "red", "records", 11, "changed")
                with self.assertRaisesRegex(ValueError, "duplicate semantic identity"):
                    projection.metrics()
            self.assertEqual(list(root.iterdir()), [])
            def writer(values):
                def populate(emit):
                    for key, payload in reversed(values):
                        emit("moves", "red", "records", key, payload)
                return populate
            changes = [{"scope": ["byFamilyAndDataset", "moves", "red", "records"]}]
            writers = [writer([(1, "before"), (2, None), (4, [])]), writer([(1, "after"), (3, None), (4, [])])]
            count = stream_differences(root, {"families": ["moves"], "datasetIndex": {"red": 0}}, changes, writers, "diff")
            self.assertEqual(count, 3)
            self.assertEqual([json.loads(line) for line in (root / "diff").read_bytes().splitlines()], [
                {"identity": ["moves", "red", "records", 1], "legacy": "before", "native": "after"},
                {"identity": ["moves", "red", "records", 2], "legacy": None},
                {"identity": ["moves", "red", "records", 3], "native": None},
            ])

    def test_reclassifies_actual_findings_and_detects_a_removed_owned_occurrence(self):
        preflight, database = [], []
        for entry in self.baseline["findings"]["entries"]:
            target = preflight if entry["phase"] == "preflight" else database
            value = {k: v for k, v in entry.items() if k not in ("phase", "scope", "occurrences")}
            target.extend([value] * entry["occurrences"])
        expected = self.moves["findings"]["entries"]
        definition = {"retainedSchemaV2ScalarFields": self.baseline["definition"]["retainedSchemaV2ScalarFields"].keys() | FAMILIES.keys()}
        def findings(scoped):
            return reconcile(expected, preflight, database, definition, scoped=scoped, inputs=MOVE_INPUTS, prefixes=MOVE_INPUT_PREFIXES)
        self.assertEqual(findings(True)["changes"], [])
        self.assertEqual(findings(False)["changes"], [])
        index = next(i for i, entry in enumerate(preflight) if entry["key"] == "Crawlers/Data/LearnsetBreeding.json")
        del preflight[index]
        delta, = findings(True)["changes"]
        self.assertEqual(delta["scope"], "projected")
        self.assertEqual(delta["candidateOccurrences"], delta["baselineOccurrences"] - 1)

    def test_cached_native_is_freshly_projected_without_regeneration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "input" / "Pokedex.sqlite"
            source.parent.mkdir()
            write_legacy_fixture(source)
            cached = root / "cache" / CATALOG_NAME
            cached.parent.mkdir()
            generation_id = legacy_generation_id(source)
            with sqlite3.connect(cached) as db:
                create_reference_database(
                    db,
                    self.baseline["manifest"]["inputIdentitySHA256"],
                    version=3,
                    generation_id=generation_id,
                )
            db.close()
            cached_digest = hashlib.sha256(cached.read_bytes()).hexdigest()
            output = root / "verification"
            flags = [
                "--repository-root", str(root / "repo"), "--crawlers-root", str(root / "crawlers"),
                "--legacy-database", str(source), "--baseline-manifest", str(BASELINE),
                "--output-dir", str(output), "--tool", "/unused", "--native-database", str(cached),
            ]
            stage_calls = []

            def stages(_tool, stage, arguments, work):
                stage_calls.append(stage)
                stage_root = Path(arguments[3])
                if stage == "inspect-legacy-reference":
                    validation = dict(self.baseline["original"])
                    validation.update(
                        snapshotSchemaVersion=self.baseline["original"]["schemaVersion"],
                        issues=[],
                        passed=True,
                    )
                    (stage_root / "validation.json").write_bytes(encode(validation))
                    (stage_root / "preflight.json").write_bytes(encode({"findings": [], "passed": True}))
                    for entity in (*FAMILIES, *COEXISTENCE_SCALAR_FIELDS, "StoredPokemonForm"):
                        (stage_root / (entity + ".jsonl")).touch()
                else:
                    self.assertEqual(stage, "verify-native-reference")
                    native_copy = Path(arguments[-1])
                    self.assertEqual(native_copy.name, CATALOG_NAME)
                    self.assertNotEqual(native_copy, cached)
                    self.assertEqual(native_copy.read_bytes(), cached.read_bytes())
                    (stage_root / "decimal-strings.json").write_bytes(b"{}")
                    (stage_root / "typed-reads.json").write_bytes(encode(self.baseline["typedReads"]))
                    (stage_root / "move-typed-reads.json").write_bytes(encode(self.moves["typedReads"]))
                    (stage_root / "coexistence-typed-reads.json").write_bytes(
                        encode(make_coexistence_readback_fixture())
                    )

            original_metrics = {
                key: self.baseline["manifest"][key]
                for key in ("total", "byFamily", "byDataset", "byFamilyAndDataset")
            }
            with (
                patch("Scripts.pokemon_reference_verification.check_reviewed_inputs"),
                patch("Scripts.pokemon_reference_verification.project", return_value=original_metrics),
                patch("Scripts.pokemon_reference_verification.run_stage", side_effect=stages),
                redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(main(flags), 5)

            report = json.loads((output / "verification.json").read_bytes())
            self.assertFalse(report["passed"])
            if stage_calls != ["inspect-legacy-reference", "verify-native-reference"]:
                self.fail(f"unexpected reference stages {stage_calls}: {report.get('error')!r}")
            self.assertEqual(hashlib.sha256(cached.read_bytes()).hexdigest(), cached_digest)

    def test_scoped_command_retains_both_failed_comparisons_when_writers_agree(self):
        # Empty streams agree with each other. Both must fail the genuine frozen counts.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "input/Pokedex.sqlite"
            source.parent.mkdir()
            write_legacy_fixture(source)
            output = root / "verification"
            flags = ["--repository-root", str(root / "repo"), "--crawlers-root", str(root / "crawlers"),
                     "--legacy-database", str(source), "--baseline-manifest", str(BASELINE),
                     "--output-dir", str(output), "--tool", str(root / "tool")]
            coexistence_typed_reads = make_coexistence_readback_fixture()
            coexistence_typed_reads.update(locations=[{"name": "Pallet Town"}], items=[{"name": "Potion"}])

            def stages(tool, stage, args, directory):
                work = directory / "stages"
                if stage == "inspect-legacy-reference":
                    original = self.baseline["original"]
                    validation = {k: original[k] for k in ("semanticDigest", "modelFingerprint", "rowCounts")}
                    validation.update(snapshotSchemaVersion=original["schemaVersion"], issues=[], passed=True)
                    (work / "validation.json").write_bytes(encode(validation))
                    (work / "preflight.json").write_bytes(encode({"findings": [], "passed": True}))
                    for entity in (*FAMILIES, *COEXISTENCE_SCALAR_FIELDS, "StoredPokemonForm"):
                        (work / (entity + ".jsonl")).touch()
                else:
                    (work / "candidate").mkdir()
                    db = sqlite3.connect(work / "candidate" / CATALOG_NAME)
                    with db:
                        create_reference_database(
                            db, self.baseline["manifest"]["inputIdentitySHA256"], version=3,
                            generation_id="legacy-store-generation",
                        )
                        db.executemany("INSERT INTO dataset VALUES (?,?)", self.moves["definition"]["datasetIndex"].items())
                    db.close()
                    (work / "decimal-strings.json").write_bytes(b"{}")
                    (work / "typed-reads.json").write_bytes(encode(self.baseline["typedReads"]))
                    (work / "move-typed-reads.json").write_bytes(encode(self.moves["typedReads"]))
                    (work / "coexistence-typed-reads.json").write_bytes(encode(coexistence_typed_reads))

            original_metrics = {k: self.baseline["manifest"][k] for k in ("total", "byFamily", "byDataset", "byFamilyAndDataset")}
            with (patch("Scripts.pokemon_reference_verification.check_reviewed_inputs"),
                  patch("Scripts.pokemon_reference_verification.project", return_value=original_metrics),
                  patch("Scripts.pokemon_reference_verification.run_stage", side_effect=stages), redirect_stderr(io.StringIO())):
                self.assertEqual(main(flags), 5)
            result = json.loads((output / "verification.json").read_bytes())
            self.assertFalse(result["passed"])
            self.assertEqual(result["projectionVersion"], 1)
            self.assertEqual(result["originalProjection"]["projectionVersion"], 1)
            self.assertEqual(result["nativeArtifactClassification"], "completeReadOnlyCoexistence")
            coexistence = result["catalogCoexistence"]
            self.assertEqual(coexistence["typedReads"], coexistence_typed_reads)
            self.assertEqual(
                coexistence["typedReadBinding"],
                {
                    "legacySHA256": result["legacy"]["sha256"],
                    "nativeSHA256": result["native"]["sha256"],
                    "valuesSHA256": hashlib.sha256(encode(coexistence_typed_reads)).hexdigest(),
                },
            )
            expanded = result["moveReference"]
            for side in ("legacy", "native"):
                self.assertEqual(expanded[side]["projection"]["total"]["records"]["count"], 0)
                self.assertTrue(expanded[side]["differences"])
                self.assertTrue(expanded["findings"][side]["changes"])
            self.assertEqual(expanded["expected"], self.moves["manifest"]["metrics"])
            self.assertEqual(expanded["typedReadBinding"]["legacySHA256"], result["legacy"]["sha256"])
            self.assertEqual(expanded["typedReadBinding"]["nativeSHA256"], result["native"]["sha256"])
            self.assertEqual(expanded["changedRowsAgainstLegacy"], 0)
            self.assertEqual((output / "diagnostics/stages/move-legacy-native-differences.jsonl").read_bytes(), b"")
            self.assertFalse((output / CATALOG_NAME).exists())

    def test_every_expanded_workload_compares_exact_ordered_values(self):
        expected = self.moves["typedReads"]
        self.assertEqual((len(expected), sum(map(len, expected.values()))), (32, 455))
        self.assertEqual(sum(not values for values in expected.values()), 8)
        for workload, values in expected.items():
            with self.subTest(workload=workload):
                actual = dict(expected)
                actual[workload] = list(values[:-1]) if values else [None]
                with self.assertRaisesRegex(ValueError, workload):
                    verify_typed_fixture(actual, expected)

    def test_companion_rejects_substituted_fixture_with_valid_original_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = companion_path(BASELINE)
            portable = Path(tmp) / path.parent.name
            shutil.copytree(path.parent, portable)
            (portable / "typed-reads.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "typed-reads.json"):
                load_move_baseline(portable / path.name, self.baseline)
