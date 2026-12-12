import json
import os
import sqlite3
from pathlib import Path
import subprocess
import tempfile
import unittest

from Scripts.tests.fixtures.reference_database import create_reference_database
from unittest.mock import patch

from Scripts import catalog_cache


TOOLCHAIN = {
    "xcode": "Xcode 27.2\nBuild version 27B52",
    "swift": "Apple Swift version 6.2",
    "pythonVersion": "3.14.0",
    "macOSVersion": "27.0",
    "macOSBuild": "27A123",
    "macOSSDK": "27.0",
    "macOSSDKBuild": "24D81",
    "architecture": "arm64",
}

GENERATION = {
    "sourceCommit": "1" * 40,
    "pipelineManifestSha256": "2" * 64,
    "crawlerRevision": "3" * 40,
    "semanticDigest": "4" * 64,
    "workflowRunId": "123456789",
    "workflowRunAttempt": "1",
}


class FingerprintFixture:
    def __init__(self, root):
        self.root = root
        self.tracked = {}
        files = {
            "Pokedex.xcodeproj/project.pbxproj": "project configuration",
            "Pokedex.xcodeproj/xcshareddata/xcschemes/DatabaseLoader.xcscheme": "loader scheme",
            "Pokedex.xcodeproj/xcshareddata/xcschemes/DatabaseValidator.xcscheme": "validator scheme",
            "Pokedex.xcodeproj/xcshareddata/xcschemes/DatabasePipeline.xcscheme": "pipeline scheme",
            "Scripts/pokedex-data-pipeline": "#!/bin/zsh\nprepare tools\n",
            "Scripts/pokedex-release-verification": "#!/bin/sh\nrun verifier\n",
            "Scripts/release_verification.py": "def verify(): return True\n",
            "Scripts/ci_catalog_verification.py": "def verify_ci_catalog(): return True\n",
            "Scripts/pokemon_reference_verification.py": "reference verifier",
            "Scripts/pokemon_reference_projection.py": "reference projection",
            "Scripts/pokemon_reference_native.py": "reference rows",
            "Scripts/move_reference_projection.py": "move and evolution projection",
            "Scripts/DataPipeline/MoveReferenceBaseline/projection-manifest.json": "{}",
            "Scripts/DataPipeline/MoveReferenceBaseline/typed-reads.json": "frozen move queries",
            "Scripts/DataPipeline/PokemonReferenceBaseline/projection-manifest.json": "{}",
            "Scripts/DataPipeline/PokemonReferenceBaseline/project.py": "original projection",
            "Scripts/check-generated-pokedex-database.sh": "verify resource",
            "Scripts/catalog_cache.py": "def cache(): return True\n",
            "Scripts/run-with-network-denied": "#!/bin/sh\nexec sandbox\n",
            "Scripts/DataPipeline/pipeline-manifest.json": json.dumps({
                "sourceInputs": [
                    {"path": "Crawlers/Data/Moves.json", "sha256": "a" * 64},
                    {"path": "Research/Pokemon.tsv", "sha256": "b" * 64},
                ],
                "modelInputs": [{
                    "path": "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/Pokedex.xcdatamodel/contents",
                    "sha256": "c" * 64,
                }],
            }),
            "Scripts/DataPipeline/crawler-source.json": json.dumps({
                "repository": "danielbyon/PikaDexCrawlers",
                "revision": "0e5672b16e66c78140a699ef32812cdc2f0d4a15",
                "sourceMapping": {"pokedexRoot": "Crawlers/", "reviewedInputPrefix": "Crawlers/Data/"},
            }),
            "Scripts/DataPipeline/Package.resolved": json.dumps({"pins": []}),
            "DatabaseLoader/main.swift": "loader source",
            "DatabaseLoader/Entities.swift": "loader entities",
            "DatabaseLoader/Extensions.swift": "loader extensions",
            "DatabaseLoader/Config.txt": "legacy unreferenced configuration",
            "DatabaseValidator/main.swift": "validator source",
            "Scripts/DatabasePipeline/main.swift": "pipeline command source",
            "Scripts/DatabasePipelineSupport/PipelineCoordinator.swift": "pipeline coordinator",
            "Scripts/DatabasePipelineSupport/PipelineIO.swift": "pipeline input checks",
            "Modules/PokedexCore/Entity/Game.swift": "authoritative game catalog",
            "Modules/PokedexCore/Persistence/AnotherCatalogType.swift": "catalog model source",
            "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/.xccurrentversion": "Pokedex.xcdatamodel\n",
            "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/Pokedex.xcdatamodel/contents": "selected model",
            "Modules/PokedexCore/Persistence/UserData.xcdatamodeld/UserData.xcdatamodel/contents": "user-owned model",
            "Modules/PokedexCore/Resources/Artwork/pokemon.png": b"artwork-v1",
            "Modules/PokedexApp/ContentView.swift": "application-only source",
            "PokedexTests/UnrelatedTests.swift": "test source",
            "Scripts/tests/test_unrelated.py": "test implementation",
            "README.md": "documentation",
        }
        executable = {
            "Scripts/pokedex-data-pipeline",
            "Scripts/pokedex-release-verification",
            "Scripts/run-with-network-denied",
        }
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8")
            self.tracked[relative] = 0o100755 if relative in executable else 0o100644

    def fingerprint(self, environment=None):
        return catalog_cache.build_catalog_fingerprint(
            self.root,
            TOOLCHAIN,
            environment=environment or {},
            tracked_files=self.tracked,
        )


class CatalogFingerprintTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.fixture = FingerprintFixture(self.root)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_fingerprint_is_deterministic_and_uses_manifest_reviewed_input_identities(self):
        first = self.fixture.fingerprint()
        second = self.fixture.fingerprint()

        self.assertEqual(first["key"], second["key"])
        self.assertRegex(first["key"], r"^pikadex-catalog-v1-[0-9a-f]{64}$")
        self.assertEqual(
            first["identity"]["reviewedInputs"],
            [
                {"path": "Crawlers/Data/Moves.json", "sha256": "a" * 64},
                {"path": "Research/Pokemon.tsv", "sha256": "b" * 64},
            ],
        )

    def test_fingerprint_runs_without_workspace_lock_packages_or_crawler_checkout(self):
        fingerprint = self.fixture.fingerprint()

        self.assertTrue(fingerprint["key"].startswith("pikadex-catalog-v1-"))
        self.assertFalse((self.root / "Pokedex.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved").exists())
        self.assertFalse((self.root / "SourcePackages").exists())
        self.assertFalse((self.root.parent / "PikaDexCrawlers").exists())
        self.assertNotIn("absolutePath", fingerprint)

    def test_current_model_selector_and_new_model_versions_invalidate_the_key(self):
        original = self.fixture.fingerprint()["key"]
        selector = self.root / "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/.xccurrentversion"
        selector.write_text("NewModel.xcdatamodel\n", encoding="utf-8")
        selected = self.fixture.fingerprint()["key"]
        self.assertNotEqual(original, selected)

        new_version = "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/NewModel.xcdatamodel/contents"
        path = self.root / new_version
        path.parent.mkdir(parents=True)
        path.write_text("new model version", encoding="utf-8")
        self.fixture.tracked[new_version] = 0o100644
        self.assertNotEqual(selected, self.fixture.fingerprint()["key"])

    def test_generation_sources_project_configuration_and_effective_configuration_invalidate(self):
        original = self.fixture.fingerprint()["key"]
        changes = (
            "Scripts/check-generated-pokedex-database.sh",
            "Scripts/pokemon_reference_verification.py",
            "Scripts/pokemon_reference_native.py",
            "Scripts/move_reference_projection.py",
            "Scripts/DataPipeline/MoveReferenceBaseline/projection-manifest.json",
            "Scripts/DataPipeline/MoveReferenceBaseline/typed-reads.json",
            "Scripts/pokemon_reference_projection.py",
            "Scripts/DataPipeline/PokemonReferenceBaseline/projection-manifest.json",
            "Scripts/DataPipeline/PokemonReferenceBaseline/project.py",
            "DatabaseLoader/main.swift",
            "DatabaseValidator/main.swift",
            "Scripts/DatabasePipeline/main.swift",
            "Scripts/DatabasePipelineSupport/PipelineCoordinator.swift",
            "Scripts/ci_catalog_verification.py",
            "Scripts/catalog_cache.py",
            "Modules/PokedexCore/Entity/Game.swift",
            "Pokedex.xcodeproj/project.pbxproj",
            "Scripts/DataPipeline/Package.resolved",
            "Scripts/DataPipeline/crawler-source.json",
        )
        for relative in changes:
            path = self.root / relative
            original_bytes = path.read_bytes()
            if relative == "Scripts/DataPipeline/crawler-source.json":
                pin = json.loads(original_bytes)
                pin["revision"] = "1" * 40
                path.write_text(json.dumps(pin), encoding="utf-8")
            else:
                path.write_bytes(original_bytes + b"\nupdated")
            self.assertNotEqual(original, self.fixture.fingerprint()["key"], relative)
            path.write_bytes(original_bytes)

        self.assertNotEqual(
            original,
            self.fixture.fingerprint({"PIKADEX_PIPELINE_CONFIGURATION": "Release"})["key"],
        )
        self.assertEqual(
            original,
            self.fixture.fingerprint({"PIKADEX_PIPELINE_CONFIGURATION": "Debug"})["key"],
        )
        self.assertNotEqual(
            original,
            self.fixture.fingerprint({"ARCHS": "x86_64"})["key"],
        )

    def test_python_and_macos_build_versions_invalidate_the_key(self):
        original = self.fixture.fingerprint()["key"]
        for name in ("pythonVersion", "macOSBuild", "macOSSDKBuild"):
            with self.subTest(name=name):
                changed = dict(TOOLCHAIN)
                changed[name] += ".changed"
                fingerprint = catalog_cache.build_catalog_fingerprint(
                    self.root,
                    changed,
                    environment={},
                    tracked_files=self.fixture.tracked,
                )
                self.assertNotEqual(original, fingerprint["key"], name)

    def test_unrelated_artwork_application_sources_tests_and_docs_do_not_invalidate(self):
        original = self.fixture.fingerprint()["key"]
        for relative in (
            "Modules/PokedexCore/Resources/Artwork/pokemon.png",
            "Modules/PokedexApp/ContentView.swift",
            "PokedexTests/UnrelatedTests.swift",
            "Scripts/tests/test_unrelated.py",
            "README.md",
            "DatabaseLoader/Config.txt",
            "Modules/PokedexCore/Persistence/UserData.xcdatamodeld/UserData.xcdatamodel/contents",
        ):
            path = self.root / relative
            path.write_bytes(path.read_bytes() + b"\nchanged")
            self.assertEqual(original, self.fixture.fingerprint()["key"], relative)

    def test_executable_scripts_require_executable_git_modes(self):
        self.fixture.tracked["Scripts/run-with-network-denied"] = 0o100644

        with self.assertRaises(catalog_cache.FingerprintInputError):
            self.fixture.fingerprint()

    def test_missing_required_model_selector_is_a_fingerprint_input_error(self):
        (self.root / "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/.xccurrentversion").unlink()

        with self.assertRaises(catalog_cache.FingerprintInputError):
            self.fixture.fingerprint()

    def test_dependency_file_below_symlinked_parent_is_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "input.swift").write_text("outside generation source", encoding="utf-8")
        (self.root / "linked-source").symlink_to(outside, target_is_directory=True)

        with self.assertRaises(catalog_cache.FingerprintInputError):
            catalog_cache._read_dependency(
                self.root,
                "linked-source/input.swift",
                0o100644,
            )


class CachePayloadTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.candidate = self.root / "candidate.sqlite"
        self.candidate.write_bytes(b"standalone candidate bytes")
        self.payload = self.root / "payload"
        self.key = "pikadex-catalog-v1-" + "d" * 64
        catalog_cache.write_cache_payload(
            self.candidate,
            self.payload,
            self.key,
            GENERATION,
            expected_sha256=catalog_cache.sha256_file(self.candidate),
            expected_bytes=self.candidate.stat().st_size,
            repository_root=self.root,
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_payload_requires_exact_metadata_digest_size_and_regular_files(self):
        result = catalog_cache.inspect_cache_payload(self.payload, self.key, owner_uid=os.getuid())

        self.assertEqual(result["candidate"], self.payload / "Pokedex.sqlite")
        self.assertEqual(result["sha256"], catalog_cache.sha256_file(result["candidate"]))
        self.assertEqual(result["bytes"], len(b"standalone candidate bytes"))
        self.assertEqual(result["generation"], GENERATION)

    def test_candidate_sidecar_rejects_same_main_database_digest(self):
        expected_hash = catalog_cache.sha256_file(self.candidate)
        expected_bytes = self.candidate.stat().st_size
        Path(str(self.candidate) + "-wal").write_bytes(b"uncheckpointed data")

        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "sidecar"):
            catalog_cache.inspect_candidate_file(
                self.candidate,
                expected_hash,
                expected_bytes,
            )

        self.assertEqual(catalog_cache.sha256_file(self.candidate), expected_hash)


    def test_payload_rejects_missing_or_malformed_generation_provenance(self):
        metadata_path = self.payload / "metadata.json"
        original = json.loads(metadata_path.read_text(encoding="utf-8"))
        for generation in ({}, {**GENERATION, "workflowRunId": "test"}):
            with self.subTest(generation=generation):
                malformed = json.loads(json.dumps(original))
                malformed["generation"] = generation
                metadata_path.write_text(json.dumps(malformed), encoding="utf-8")
                with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "generation provenance"):
                    catalog_cache.inspect_cache_payload(self.payload, self.key)
        metadata_path.write_text(json.dumps(original), encoding="utf-8")

    def test_payload_rejects_wrong_fingerprint_digest_size_and_extra_files(self):
        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(self.payload, "pikadex-catalog-v1-" + "0" * 64)

        candidate = self.payload / "Pokedex.sqlite"
        candidate.write_bytes(b"mutated")
        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

        self.tearDown()
        self.setUp()
        (self.payload / "unexpected.txt").write_text("extra", encoding="utf-8")
        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

    def test_payload_rejects_incomplete_timeout_restore_and_sqlite_sidecars(self):
        (self.payload / "Pokedex.sqlite").unlink()
        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

        self.tearDown()
        self.setUp()
        (self.payload / "Pokedex.sqlite-wal").write_bytes(b"sidecar")
        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

    def test_payload_symlinks_are_rejected_without_touching_their_target(self):
        target = self.root / "outside.sqlite"
        target.write_bytes(b"outside data")
        candidate = self.payload / "Pokedex.sqlite"
        candidate.unlink()
        candidate.symlink_to(target)

        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(self.payload, self.key)
        self.assertEqual(target.read_bytes(), b"outside data")

    def test_payload_root_symlink_is_rejected(self):
        alias = self.root / "payload-alias"
        alias.symlink_to(self.payload, target_is_directory=True)

        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(alias, self.key)

    def test_candidate_swap_to_symlink_does_not_change_target_or_publish_link(self):
        candidate = self.root / "candidate-to-swap.sqlite"
        candidate.write_bytes(b"initial candidate")
        target = self.root / "outside.sqlite"
        target.write_bytes(b"outside candidate")
        original_mode = target.stat().st_mode & 0o777
        original_lstat = catalog_cache._lstat_regular_file
        swapped = False

        def swap_after_inspection(path, owner_uid):
            nonlocal swapped
            information = original_lstat(path, owner_uid)
            if path == candidate and not swapped:
                swapped = True
                path.unlink()
                path.symlink_to(target)
            return information

        with patch.object(catalog_cache, "_lstat_regular_file", side_effect=swap_after_inspection):
            with self.assertRaises(catalog_cache.CacheCandidateRejected):
                catalog_cache.write_cache_payload(
                    candidate,
                    self.root / "swapped-payload",
                    self.key,
                    GENERATION,
                    expected_sha256=catalog_cache.sha256_file(candidate),
                    expected_bytes=candidate.stat().st_size,
                    repository_root=self.root,
                )

        self.assertEqual(target.read_bytes(), b"outside candidate")
        self.assertEqual(target.stat().st_mode & 0o777, original_mode)
        published_database = self.root / "swapped-payload/Pokedex.sqlite"
        self.assertFalse(published_database.is_symlink())


    def test_cached_candidate_copy_creates_safe_parents_and_rejects_symlinked_parent(self):
        metadata = json.loads((self.payload / "metadata.json").read_text(encoding="utf-8"))
        cached_database = self.payload / "Pokedex.sqlite"
        expected = metadata["candidate"]
        destination = self.root / "work" / "candidate.sqlite"

        result = catalog_cache.copy_cached_candidate(
            cached_database,
            destination,
            expected["sha256"],
            expected["bytes"],
            repository_root=self.root,
        )
        self.assertEqual(result, {"sha256": expected["sha256"], "bytes": expected["bytes"]})
        self.assertEqual(destination.read_bytes(), cached_database.read_bytes())

        outside = self.root / "outside"
        outside.mkdir()
        linked_parent = self.root / "linked-work"
        linked_parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(catalog_cache.CacheCandidateInfrastructureError):
            catalog_cache.copy_cached_candidate(
                cached_database,
                linked_parent / "candidate.sqlite",
                expected["sha256"],
                expected["bytes"],
                repository_root=self.root,
            )
        self.assertFalse((outside / "candidate.sqlite").exists())

    def test_copy_supports_distinct_owned_source_and_destination_roots(self):
        with tempfile.TemporaryDirectory() as source_directory, tempfile.TemporaryDirectory() as destination_directory:
            source_root = Path(source_directory)
            destination_root = Path(destination_directory)
            source = source_root / "work" / "Pokedex.sqlite"
            source.parent.mkdir()
            source.write_bytes(b"external verifier candidate")
            payload = self.root / "external-source-payload"

            generated = catalog_cache.write_cache_payload(
                source,
                payload,
                self.key,
                GENERATION,
                expected_sha256=catalog_cache.sha256_file(source),
                expected_bytes=source.stat().st_size,
                repository_root=self.root,
                source_root=source_root,
            )
            candidate = catalog_cache.inspect_cache_payload(payload, self.key)
            destination = destination_root / "verification" / "candidate.sqlite"
            imported = catalog_cache.copy_cached_candidate(
                candidate["candidate"],
                destination,
                generated["sha256"],
                generated["bytes"],
                repository_root=self.root,
                destination_root=destination_root,
            )
            self.assertEqual(imported["sha256"], generated["sha256"])
            self.assertEqual(destination.read_bytes(), b"external verifier candidate")

    def test_failed_exclusive_copy_preserves_preexisting_destination(self):
        metadata = json.loads((self.payload / "metadata.json").read_text(encoding="utf-8"))
        source = self.payload / "Pokedex.sqlite"
        destination = self.root / "existing-work" / "candidate.sqlite"
        destination.parent.mkdir()
        destination.write_bytes(b"preserve existing file")

        with self.assertRaises(catalog_cache.CacheCandidateInfrastructureError):
            catalog_cache.copy_cached_candidate(
                source,
                destination,
                metadata["candidate"]["sha256"],
                metadata["candidate"]["bytes"],
                repository_root=self.root,
            )

        self.assertEqual(destination.read_bytes(), b"preserve existing file")


class CacheGenerationProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.fixture = FingerprintFixture(self.root)
        self.fingerprint = self.fixture.fingerprint()
        self.generation = {
            **GENERATION,
            "pipelineManifestSha256": self.fingerprint["identity"]["pipelineManifestSha256"],
            "crawlerRevision": self.fingerprint["identity"]["crawler"]["revision"],
        }
        self.validation_report = {
            "databaseRole": "candidate",
            "passed": True,
            "semanticDigest": self.generation["semanticDigest"],
        }

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_reconciles_current_inputs_without_requiring_original_run_identity(self):
        result = catalog_cache.reconcile_generation_provenance(
            self.generation,
            self.fingerprint,
            self.validation_report,
        )

        self.assertEqual(result, self.generation)
        self.assertNotEqual(result["sourceCommit"], self.fingerprint["identity"].get("sourceCommit"))
        self.assertNotEqual(result["workflowRunId"], "current-run")

    def test_rejects_manifest_crawler_or_semantic_digest_mismatch(self):
        for field, value in (
            ("pipelineManifestSha256", "f" * 64),
            ("crawlerRevision", "e" * 40),
            ("semanticDigest", "d" * 64),
        ):
            with self.subTest(field=field):
                generation = dict(self.generation)
                generation[field] = value
                with self.assertRaises(catalog_cache.CacheCandidateRejected):
                    catalog_cache.reconcile_generation_provenance(
                        generation,
                        self.fingerprint,
                        self.validation_report,
                    )

        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.reconcile_generation_provenance(
                self.generation,
                self.fingerprint,
                {**self.validation_report, "passed": False},
            )


class CacheStagingTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.payload = catalog_cache.prepare_cache_staging(self.root)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_partial_restore_symlinks_are_unlinked_without_touching_targets(self):
        target = self.root / "outside.sqlite"
        target.write_bytes(b"outside data")
        (self.payload / "partial.sqlite").symlink_to(target)

        cleared = catalog_cache.clear_partial_cache_payload(self.root)

        self.assertEqual(cleared, self.payload)
        self.assertEqual(list(self.payload.iterdir()), [])
        self.assertEqual(target.read_bytes(), b"outside data")

    def test_nested_directory_in_partial_restore_is_preserved_and_blocks_save(self):
        unexpected = self.payload / "unexpected"
        unexpected.mkdir()

        with self.assertRaises(catalog_cache.CacheStagingUnavailable):
            catalog_cache.clear_partial_cache_payload(self.root)

        self.assertTrue(unexpected.is_dir())


class CacheActionOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.key = "pikadex-catalog-v1-" + "a" * 64

    def test_restore_accepts_only_an_exact_key_and_hit(self):
        exact = catalog_cache.classify_cache_restore(
            "success", "true", self.key, self.key, self.key
        )
        partial = catalog_cache.classify_cache_restore(
            "success", "false", self.key, self.key + "-stale", self.key
        )

        self.assertEqual(exact["status"], "exact_hit")
        self.assertTrue(exact["accepted"])
        self.assertEqual(partial["status"], "partial_match_rejected")
        self.assertFalse(partial["accepted"])

    def test_restore_failure_and_missing_outputs_remain_distinct_and_unresolved(self):
        failed = catalog_cache.classify_cache_restore("failure", "", self.key, "", self.key)
        no_match = catalog_cache.classify_cache_restore("success", "", self.key, "", self.key)

        self.assertEqual(failed["status"], "step_failure")
        self.assertFalse(failed["accepted"])
        self.assertEqual(no_match["status"], "no_exact_match_unclassified")
        self.assertFalse(no_match["accepted"])

    def test_forced_regeneration_records_bypass(self):
        result = catalog_cache.classify_cache_restore("skipped", "", "", "", self.key, forced=True)

        self.assertEqual(result["status"], "bypassed")
        self.assertFalse(result["accepted"])

    def test_successful_save_step_without_publication_evidence_is_unconfirmed(self):
        result = catalog_cache.classify_cache_publication(
            attempted=True,
            step_outcome="success",
            key=self.key,
        )

        self.assertEqual(result["status"], "unconfirmed")

    def test_native_save_log_confirms_only_the_exact_key(self):
        confirmed = catalog_cache.classify_cache_publication(
            attempted=True,
            step_outcome="success",
            key=self.key,
            action_log=f"Cache saved with key: {self.key}",
        )
        conflict = catalog_cache.classify_cache_publication(
            attempted=True,
            step_outcome="success",
            key=self.key,
            action_log="Cache already exists; save skipped",
        )

        self.assertEqual(confirmed["status"], "confirmed_publication")
        self.assertEqual(conflict["status"], "existing_or_concurrent_conflict")

    def test_lookup_presence_does_not_prove_current_attempt_published(self):
        result = catalog_cache.classify_cache_publication(
            attempted=True,
            step_outcome="success",
            key=self.key,
            lookup_key=self.key,
        )

        self.assertEqual(result["status"], "entry_available_unattributed")

    def test_publication_classifies_unattempted_and_native_failure_outcomes(self):
        not_attempted = catalog_cache.classify_cache_publication(
            attempted=False,
            step_outcome="skipped",
            key=self.key,
        )
        service_failure = catalog_cache.classify_cache_publication(
            attempted=True,
            step_outcome="failure",
            key=self.key,
            action_log="Failed to save cache: service unavailable",
        )
        unclassified_failure = catalog_cache.classify_cache_publication(
            attempted=True,
            step_outcome="failure",
            key=self.key,
        )

        self.assertEqual(not_attempted["status"], "not_attempted")
        self.assertEqual(service_failure["status"], "confirmed_service_failure")
        self.assertEqual(unclassified_failure["status"], "step_failure_unclassified")


class FingerprintGitInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.fixture = FingerprintFixture(self.root)
        for relative in catalog_cache.EXECUTABLE_FILES:
            os.chmod(self.root / relative, 0o755)
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_git_inventory_ignores_artwork_but_rejects_untracked_generation_source(self):
        artwork = self.root / "Modules/PokedexCore/Resources/Artwork/unrelated.png"
        artwork.parent.mkdir(parents=True, exist_ok=True)
        artwork.write_bytes(b"artwork")

        fingerprint = catalog_cache.build_catalog_fingerprint(self.root, TOOLCHAIN, environment={})
        self.assertTrue(fingerprint["key"].startswith("pikadex-catalog-v1-"))

        source = self.root / "DatabaseLoader/UntrackedGenerationInput.swift"
        source.write_text("struct NewGenerationInput {}\n", encoding="utf-8")
        with self.assertRaisesRegex(catalog_cache.FingerprintInputError, "Untracked catalog input"):
            catalog_cache.build_catalog_fingerprint(self.root, TOOLCHAIN, environment={})

    def test_git_inventory_rejects_unmerged_entries_and_missing_required_configuration(self):
        tracked = catalog_cache._tracked_file_modes(self.root)
        tracked["DatabaseLoader/main.swift"] = 0o160000
        with self.assertRaisesRegex(catalog_cache.FingerprintInputError, "unsupported Git mode"):
            catalog_cache.build_catalog_fingerprint(
                self.root,
                TOOLCHAIN,
                environment={},
                tracked_files=tracked,
            )

        missing = catalog_cache._tracked_file_modes(self.root)
        missing.pop("Pokedex.xcodeproj/project.pbxproj")
        with self.assertRaisesRegex(catalog_cache.FingerprintInputError, "Required tracked catalog input"):
            catalog_cache.build_catalog_fingerprint(
                self.root,
                TOOLCHAIN,
                environment={},
                tracked_files=missing,
            )


class CachePayloadRejectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.candidate = self.root / "candidate.sqlite"
        self.candidate.write_bytes(b"standalone candidate bytes")
        self.payload = self.root / "build" / "ci-catalog-cache" / "payload"
        self.payload.parent.mkdir(parents=True)
        self.key = "pikadex-catalog-v1-" + "9" * 64
        catalog_cache.write_cache_payload(
            self.candidate,
            self.payload,
            self.key,
            GENERATION,
            expected_sha256=catalog_cache.sha256_file(self.candidate),
            expected_bytes=self.candidate.stat().st_size,
            repository_root=self.root,
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_payload_rejects_malformed_metadata_json_and_schema(self):
        metadata = self.payload / "metadata.json"
        metadata.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "metadata is malformed"):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

        metadata.write_text(json.dumps({"schemaVersion": 1, "fingerprint": self.key}), encoding="utf-8")
        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "unexpected shape"):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

    def test_payload_rejects_oversized_metadata_before_unbounded_read(self):
        metadata = self.payload / "metadata.json"
        metadata.write_bytes(b" " * (catalog_cache.MAX_CACHE_METADATA_BYTES + 1))

        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "read limit"):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

    def test_payload_rejects_malformed_candidate_identity_and_unsafe_file_metadata(self):
        metadata_path = self.payload / "metadata.json"
        original = json.loads(metadata_path.read_text(encoding="utf-8"))
        for update in (
            {"path": "elsewhere.sqlite"},
            {"sha256": "bad"},
            {"bytes": 0},
        ):
            with self.subTest(update=update):
                malformed = json.loads(json.dumps(original))
                malformed["candidate"].update(update)
                metadata_path.write_text(json.dumps(malformed), encoding="utf-8")
                with self.assertRaises(catalog_cache.CacheCandidateRejected):
                    catalog_cache.inspect_cache_payload(self.payload, self.key)

        metadata_path.write_text(json.dumps(original), encoding="utf-8")
        candidate = self.payload / "Pokedex.sqlite"
        os.chmod(candidate, 0o666)
        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "writable by another user"):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

    def test_payload_rejects_hardlinks_and_metadata_symlinks(self):
        candidate = self.payload / "Pokedex.sqlite"
        os.link(candidate, self.root / "candidate-hardlink.sqlite")
        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "unsafe"):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

        (self.root / "candidate-hardlink.sqlite").unlink()
        outside = self.root / "metadata-copy.json"
        outside.write_bytes((self.payload / "metadata.json").read_bytes())
        (self.payload / "metadata.json").unlink()
        (self.payload / "metadata.json").symlink_to(outside)
        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.inspect_cache_payload(self.payload, self.key)

    def test_copy_rejects_digest_mismatch_and_removes_partial_destination(self):
        source = self.payload / "Pokedex.sqlite"
        destination = self.root / "work" / "candidate.sqlite"
        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "changed while it was copied"):
            catalog_cache.copy_cached_candidate(
                source,
                destination,
                "0" * 64,
                source.stat().st_size,
                repository_root=self.root,
            )
        self.assertFalse(destination.exists())

    def test_legacy_cache_save_rejects_native_bytes_renamed_after_validation(self):
        digest = catalog_cache.sha256_file(self.candidate)
        size = self.candidate.stat().st_size
        renamed = self.root / "Pokedex.sqlite"
        with sqlite3.connect(renamed) as db:
            create_reference_database(db, "reviewed-input-identity")
        db.close()
        destination = self.root / "native-payload"
        with self.assertRaises(catalog_cache.CacheCandidateRejected):
            catalog_cache.write_cache_payload(
                renamed, destination, self.key, GENERATION, repository_root=self.root,
                expected_sha256=digest, expected_bytes=size,
            )
        self.assertEqual(list(destination.iterdir()), [])

    def test_write_rejects_sidecars_and_nonempty_payload_directories(self):
        (Path(str(self.candidate) + "-wal")).write_bytes(b"sidecar")
        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "not standalone"):
            catalog_cache.write_cache_payload(
                self.candidate,
                self.root / "sidecar-payload",
                self.key,
                GENERATION,
                expected_sha256=catalog_cache.sha256_file(self.candidate),
                expected_bytes=self.candidate.stat().st_size,
                repository_root=self.root,
            )

        (Path(str(self.candidate) + "-wal")).unlink()
        occupied = self.root / "occupied-payload"
        occupied.mkdir()
        (occupied / "keep.txt").write_text("preserve", encoding="utf-8")
        with self.assertRaisesRegex(catalog_cache.CacheCandidateRejected, "Refusing to overwrite"):
            catalog_cache.write_cache_payload(
                self.candidate,
                occupied,
                self.key,
                GENERATION,
                expected_sha256=catalog_cache.sha256_file(self.candidate),
                expected_bytes=self.candidate.stat().st_size,
                repository_root=self.root,
            )
        self.assertEqual((occupied / "keep.txt").read_text(encoding="utf-8"), "preserve")


class CacheStagingRejectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_staging_rejects_symlinked_build_component_without_touching_target(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "preserve.txt").write_text("outside", encoding="utf-8")
        (self.root / "build").symlink_to(outside, target_is_directory=True)

        with self.assertRaises(catalog_cache.CacheStagingUnavailable):
            catalog_cache.prepare_cache_staging(self.root)
        self.assertEqual((outside / "preserve.txt").read_text(encoding="utf-8"), "outside")

    def test_staging_rejects_wrong_marker_and_nonempty_payload(self):
        cache_root = self.root / "build" / "ci-catalog-cache"
        payload = cache_root / "payload"
        payload.mkdir(parents=True)
        marker = cache_root / catalog_cache.CACHE_STAGING_MARKER
        marker.write_text("wrong owner marker\n", encoding="utf-8")
        with self.assertRaisesRegex(catalog_cache.CacheStagingUnavailable, "unexpected contents"):
            catalog_cache.prepare_cache_staging(self.root)

        marker.write_text(catalog_cache.CACHE_STAGING_MARKER_CONTENT, encoding="utf-8")
        (payload / "unexpected.txt").write_text("preserve", encoding="utf-8")
        with self.assertRaisesRegex(catalog_cache.CacheStagingUnavailable, "not empty"):
            catalog_cache.prepare_cache_staging(self.root)

    def test_partial_clear_requires_owned_marker_and_removes_only_files(self):
        payload = catalog_cache.prepare_cache_staging(self.root)
        (payload / "partial.sqlite").write_bytes(b"partial")
        result = catalog_cache.clear_partial_cache_payload(self.root)
        self.assertEqual(result, payload)
        self.assertEqual(list(payload.iterdir()), [])

        marker = self.root / "build" / "ci-catalog-cache" / catalog_cache.CACHE_STAGING_MARKER
        marker.write_text("invalid\n", encoding="utf-8")
        with self.assertRaises(catalog_cache.CacheStagingUnavailable):
            catalog_cache.clear_partial_cache_payload(self.root)

    def test_payload_enumeration_infrastructure_error_disables_cache_staging(self):
        catalog_cache.prepare_cache_staging(self.root)

        with (
            patch.object(
                catalog_cache,
                "_payload_entries",
                side_effect=catalog_cache.CacheCandidateInfrastructureError("permission denied"),
            ),
            self.assertRaisesRegex(catalog_cache.CacheStagingUnavailable, "permission denied"),
        ):
            catalog_cache.prepare_cache_staging(self.root)


if __name__ == "__main__":
    unittest.main()
