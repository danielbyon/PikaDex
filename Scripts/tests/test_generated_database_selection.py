import hashlib
import os
import sqlite3
from pathlib import Path
import subprocess
import tempfile
import unittest

from Scripts.tests.fixtures.reference_database import create_reference_database


SCRIPT = Path(__file__).resolve().parents[1] / "check-generated-pokedex-database.sh"
RESOURCE_RELATIVE_PATH = Path("Products/PokedexCore.framework/Pokedex.sqlite")


class GeneratedDatabaseSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.model = Path(fixture.name) / "Pokedex.mom"
        source = SCRIPT.parent.parent / "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/Pokedex.xcdatamodel"
        subprocess.run(["/usr/bin/xcrun", "momc", str(source), str(cls.model)], check=True, capture_output=True)

    def make_legacy_store(self, database, *, changed_attribute=False):
        script = """
        ObjC.import("CoreData")
        function run(argv) {
            const model = $.NSManagedObjectModel.alloc.initWithContentsOfURL($.NSURL.fileURLWithPath($(argv[0])))
            if (argv[2] === "changed") {
                const pokemon = model.entitiesByName.objectForKey($("StoredPokemon"))
                const attribute = pokemon.attributesByName.allValues.firstObject
                attribute.versionHashModifier = $("incompatible catalog fixture")
            }
            const coordinator = $.NSPersistentStoreCoordinator.alloc.initWithManagedObjectModel(model)
            const options = $.NSMutableDictionary.alloc.init
            options.setObjectForKey($({journal_mode: "DELETE"}), $.NSSQLitePragmasOption)
            const error = Ref()
            const store = coordinator.addPersistentStoreWithTypeConfigurationURLOptionsError(
                $.NSSQLiteStoreType, null, $.NSURL.fileURLWithPath($(argv[1])), options, error
            )
            if (!store || store.isNil()) throw Error(ObjC.unwrap(error[0].localizedDescription))
            if (!coordinator.removePersistentStoreError(store, error)) throw Error("Could not close fixture store")
        }
        """
        subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-", str(self.model), str(database),
                        "changed" if changed_attribute else "current"],
                       input=script, text=True, check=True, capture_output=True)
        return database.read_bytes()

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.source_database = self.root / "Modules/PokedexCore/Resources/Database/Pokedex.sqlite"
        self.source_database.parent.mkdir(parents=True)
        self.target_build_directory = self.root / "Build"
        self.resource = self.target_build_directory / RESOURCE_RELATIVE_PATH

    def tearDown(self):
        self.temporary_directory.cleanup()

    def run_copy_phase(self, candidate=None, skip_check=False, expected_hash=None):
        environment = os.environ.copy()
        environment.update(
            {
                "SRCROOT": str(self.root),
                "TARGET_BUILD_DIR": str(self.target_build_directory),
                "UNLOCALIZED_RESOURCES_FOLDER_PATH": "Products/PokedexCore.framework",
            }
        )
        if candidate is None:
            environment.pop("PIKADEX_GENERATED_DATABASE_PATH", None)
        else:
            environment["PIKADEX_GENERATED_DATABASE_PATH"] = str(candidate)
        environment.pop("PIKADEX_GENERATED_DATABASE_SHA256", None)
        if expected_hash is not None:
            environment["PIKADEX_GENERATED_DATABASE_SHA256"] = expected_hash
        if skip_check:
            environment["PIKADEX_SKIP_GENERATED_DATABASE_CHECK"] = "YES"
        return subprocess.run(
            ["/bin/sh", str(SCRIPT)],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_explicit_candidate_is_packaged_without_changing_default_database(self):
        self.source_database.write_bytes(b"developer database")
        sidecars = {
            suffix: Path(f"{self.source_database}{suffix}")
            for suffix in ("-wal", "-shm", "-journal")
        }
        for suffix, sidecar in sidecars.items():
            sidecar.write_bytes(f"developer sidecar {suffix}".encode())
        candidate = self.root / "candidate/Pokedex.sqlite"
        candidate.parent.mkdir()
        verified = self.make_legacy_store(candidate)

        result = self.run_copy_phase(candidate, expected_hash=hashlib.sha256(verified).hexdigest())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.resource.read_bytes(), verified)
        self.assertEqual(self.source_database.read_bytes(), b"developer database")
        for suffix, sidecar in sidecars.items():
            self.assertEqual(sidecar.read_bytes(), f"developer sidecar {suffix}".encode())

    def test_missing_explicit_candidate_fails_without_fallback_or_stale_resource(self):
        self.source_database.write_bytes(b"developer database")
        self.resource.parent.mkdir(parents=True)
        self.resource.write_bytes(b"stale packaged database")
        missing_candidate = self.root / "missing/Pokedex.sqlite"

        result = self.run_copy_phase(missing_candidate)

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.resource.exists())
        self.assertEqual(self.source_database.read_bytes(), b"developer database")

    def test_selected_store_with_a_sidecar_is_rejected_before_copy(self):
        current = self.make_legacy_store(self.source_database)
        self.resource.parent.mkdir(parents=True)
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = Path(str(self.source_database) + suffix)
                sidecar.touch()
                self.resource.write_bytes(current)
                result = self.run_copy_phase()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.resource.exists())
                self.assertTrue(sidecar.exists())
                sidecar.unlink()

    def test_reused_resource_directory_rejects_regular_and_broken_destination_sidecars(self):
        legacy = self.make_legacy_store(self.source_database)
        self.resource.parent.mkdir(parents=True)
        for suffix in ("-wal", "-shm", "-journal"):
            for matching in (False, True):
                for broken_link in (False, True):
                    with self.subTest(suffix=suffix, matching=matching, broken_link=broken_link):
                        self.resource.write_bytes(legacy if matching else b"previous product")
                        sidecar = Path(str(self.resource) + suffix)
                        if broken_link:
                            sidecar.symlink_to(self.root / "missing-sidecar")
                        else:
                            sidecar.write_bytes(b"stale product sidecar")
                        result = self.run_copy_phase()
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("Packaged legacy catalog has a SQLite sidecar", result.stderr)
                        self.assertFalse(self.resource.exists())
                        self.assertTrue(os.path.lexists(sidecar))
                        sidecar.unlink()

    def test_repeated_build_replaces_resource_when_candidate_bytes_change(self):
        self.source_database.write_bytes(b"developer database")
        first_candidate = self.root / "candidate/first.sqlite"
        second_candidate = self.root / "candidate/second.sqlite"
        first_candidate.parent.mkdir()
        self.make_legacy_store(first_candidate)
        second = self.make_legacy_store(second_candidate)

        first_result = self.run_copy_phase(first_candidate)
        second_result = self.run_copy_phase(second_candidate)

        self.assertEqual(first_result.returncode, 0, first_result.stderr)
        self.assertEqual(second_result.returncode, 0, second_result.stderr)
        self.assertEqual(self.resource.read_bytes(), second)

    def test_no_override_keeps_the_ordinary_source_database_behavior(self):
        ordinary = self.make_legacy_store(self.source_database)

        result = self.run_copy_phase()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.resource.read_bytes(), ordinary)

    def test_renamed_native_catalog_is_rejected_even_when_already_packaged(self):
        with sqlite3.connect(self.source_database) as db:
            create_reference_database(db, "reviewed-input-identity")
        db.close()
        native = self.source_database.read_bytes()
        self.resource.parent.mkdir(parents=True)
        for expected_hash in (None, hashlib.sha256(native).hexdigest(), "0" * 64):
            with self.subTest(expected_hash=expected_hash):
                self.resource.write_bytes(native)
                result = self.run_copy_phase(expected_hash=expected_hash)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.resource.exists())
                self.assertEqual(self.source_database.read_bytes(), native)

    def test_ordinary_resource_rejects_the_same_entities_with_a_different_attribute_hash(self):
        current = self.make_legacy_store(self.source_database, changed_attribute=True)
        self.resource.parent.mkdir(parents=True)
        self.resource.write_bytes(current)
        result = self.run_copy_phase()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Incompatible Pokedex model version hash", result.stderr)
        self.assertFalse(self.resource.exists())
        self.assertEqual(self.source_database.read_bytes(), current)

    def test_old_verified_digest_rejects_another_complete_cached_resource(self):
        first = self.make_legacy_store(self.source_database)
        second = self.root / "another.sqlite"
        current = self.make_legacy_store(second)
        self.resource.parent.mkdir(parents=True)
        self.resource.write_bytes(current)
        result = self.run_copy_phase(second, expected_hash=hashlib.sha256(first).hexdigest())
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.resource.exists())

    def test_tooling_skip_is_preserved_when_no_candidate_override_is_selected(self):
        self.resource.parent.mkdir(parents=True)
        self.resource.write_bytes(b"stale resource")

        result = self.run_copy_phase(skip_check=True)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.resource.exists())


if __name__ == "__main__":
    unittest.main()
