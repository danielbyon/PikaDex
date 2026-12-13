import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "check-generated-pokedex-database.sh"
MODEL = SCRIPT.parent.parent / "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/Pokedex.xcdatamodel"
RESOURCE_DIRECTORY = Path("Products/PokedexCore.framework")
RESOURCE_NAMES = ("Pokedex.sqlite", "PokemonReference.sqlite", "CatalogPair.json")
NATIVE_SCOPE = (
    "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions,"
    "locations,maps,encounters,items,bagItems,berryDetails"
)
INPUT_IDENTITY = hashlib.sha256(b"small catalog-selection test fixture").hexdigest()
PAIR_ENVIRONMENT = {
    "legacy_path": "PIKADEX_GENERATED_DATABASE_PATH",
    "legacy_sha256": "PIKADEX_GENERATED_DATABASE_SHA256",
    "native_path": "PIKADEX_NATIVE_DATABASE_PATH",
    "native_sha256": "PIKADEX_NATIVE_DATABASE_SHA256",
    "descriptor_path": "PIKADEX_CATALOG_PAIR_DESCRIPTOR_PATH",
    "descriptor_sha256": "PIKADEX_CATALOG_PAIR_DESCRIPTOR_SHA256",
}


class GeneratedDatabaseSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.model = Path(fixture.name) / "Pokedex.mom"
        subprocess.run(["/usr/bin/xcrun", "momc", str(MODEL), str(cls.model)], check=True, capture_output=True)

    def make_legacy_store(self, database, *, changed_attribute=False):
        database = Path(database)
        database.parent.mkdir(parents=True, exist_ok=True)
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
        subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", "-", str(self.model), str(database),
             "changed" if changed_attribute else "current"],
            input=script,
            text=True,
            check=True,
            capture_output=True,
        )
        with sqlite3.connect(database) as store:
            row = store.execute("SELECT Z_UUID FROM Z_METADATA").fetchone()
        self.legacy_generation_ids[database.resolve()] = row[0]
        return database.read_bytes()

    @staticmethod
    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def make_pair(
        self,
        legacy,
        directory,
        *,
        generation_id=None,
        input_identity=INPUT_IDENTITY,
        native_generation_id=None,
        native_input_identity=None,
        native_schema_version=3,
    ):
        """Create a small pair descriptor and SQLite native-catalog fixture."""
        legacy = Path(legacy)
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        native = directory / "PokemonReference.sqlite"
        descriptor = directory / "CatalogPair.json"
        generation_id = generation_id or self.legacy_generation_ids[legacy.resolve()]
        native_generation_id = native_generation_id or generation_id
        native_input_identity = native_input_identity or input_identity
        if native.exists():
            native.unlink()

        with sqlite3.connect(native) as database:
            database.execute(
                "CREATE TABLE catalogMetadata (format TEXT NOT NULL, version INTEGER NOT NULL, "
                "scope TEXT NOT NULL, inputIdentity TEXT NOT NULL, generationID TEXT NOT NULL)"
            )
            database.execute(
                "INSERT INTO catalogMetadata VALUES (?, ?, ?, ?, ?)",
                ("PokemonReference", native_schema_version, NATIVE_SCOPE, native_input_identity, native_generation_id),
            )

        contents = {
            "format": "PokedexCatalogPair",
            "schemaVersion": 1,
            "generationID": generation_id,
            "inputIdentity": input_identity,
            "artifacts": {
                "legacy": {
                    "fileName": "Pokedex.sqlite",
                    "format": "CoreData",
                    "sha256": self.digest(legacy),
                    "bytes": legacy.stat().st_size,
                    "generationID": generation_id,
                },
                "native": {
                    "fileName": "PokemonReference.sqlite",
                    "format": "PokemonReference",
                    "schemaVersion": native_schema_version,
                    "scope": NATIVE_SCOPE,
                    "sha256": self.digest(native),
                    "bytes": native.stat().st_size,
                    "generationID": native_generation_id,
                },
            },
        }
        descriptor.write_text(json.dumps(contents, sort_keys=True, separators=(",", ":")) + "\n")
        return {
            "legacy": legacy,
            "native": native,
            "descriptor": descriptor,
            "contents": contents,
            "input_identity": input_identity,
            "generation_id": generation_id,
            "legacy_sha256": self.digest(legacy),
            "native_sha256": self.digest(native),
            "descriptor_sha256": self.digest(descriptor),
        }

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.source_directory = self.root / "Modules/PokedexCore/Resources/Database"
        self.source_database = self.source_directory / "Pokedex.sqlite"
        self.target_build_directory = self.root / "Build"
        self.resources = self.target_build_directory / RESOURCE_DIRECTORY
        self.resource_paths = {name: self.resources / name for name in RESOURCE_NAMES}
        self.legacy_generation_ids = {}

    def tearDown(self):
        self.temporary_directory.cleanup()

    def run_copy_phase(
        self,
        pair=None,
        *,
        skip_check=False,
        expected_legacy_hash=None,
        expected_descriptor_hash=None,
        path_overrides=None,
        replace_source_directory_after_validation=None,
        mutate_file_after_validation=None,
        unset=(),
    ):
        environment = os.environ.copy()
        for name in PAIR_ENVIRONMENT.values():
            environment.pop(name, None)
        environment.update(
            {
                "SRCROOT": str(self.root),
                "TARGET_BUILD_DIR": str(self.target_build_directory),
                "UNLOCALIZED_RESOURCES_FOLDER_PATH": str(RESOURCE_DIRECTORY),
            }
        )

        if pair is None and self.source_database.exists() and not skip_check:
            pair = self.make_pair(
                self.source_database,
                self.source_directory,
            )
        if pair is not None:
            values = {
                "legacy_path": str(pair["legacy"]),
                "legacy_sha256": expected_legacy_hash or pair["legacy_sha256"],
                "native_path": str(pair["native"]),
                "native_sha256": pair["native_sha256"],
                "descriptor_path": str(pair["descriptor"]),
                "descriptor_sha256": expected_descriptor_hash or pair["descriptor_sha256"],
            }
            values.update(path_overrides or {})
            environment.update({PAIR_ENVIRONMENT[key]: value for key, value in values.items()})
        for key in unset:
            environment.pop(PAIR_ENVIRONMENT[key], None)
        if skip_check:
            environment["PIKADEX_SKIP_GENERATED_DATABASE_CHECK"] = "YES"
        else:
            environment.pop("PIKADEX_SKIP_GENERATED_DATABASE_CHECK", None)
        if (
            replace_source_directory_after_validation is not None
            or mutate_file_after_validation is not None
        ):
            hook_directory = self.root / "python-hook"
            hook_directory.mkdir()
            replacement_marker = self.root / "pair-directory-replaced"
            hook = hook_directory / "python3"
            mutation = ""
            if replace_source_directory_after_validation is not None:
                source_directory = Path(replace_source_directory_after_validation)
                replacement_directory = self.root / "replacement-pair-directory"
                backup_directory = self.root / "previous-pair-directory"
                mutation = (
                    f"    /bin/cp -R {shlex.quote(str(source_directory))} "
                    f"{shlex.quote(str(replacement_directory))} || exit \"$?\"\n"
                    f"    /bin/mv {shlex.quote(str(source_directory))} "
                    f"{shlex.quote(str(backup_directory))} || exit \"$?\"\n"
                    f"    /bin/mv {shlex.quote(str(replacement_directory))} "
                    f"{shlex.quote(str(source_directory))} || exit \"$?\"\n"
                )
            else:
                selected_file = Path(mutate_file_after_validation)
                mutation = f"    printf '\\n' >> {shlex.quote(str(selected_file))} || exit \"$?\"\n"
            hook.write_text(
                "#!/bin/sh\n"
                f"{shlex.quote(sys.executable)} \"$@\"\n"
                "status=$?\n"
                "if [ \"${status}\" -eq 0 ] && [ \"$#\" -ge 9 ] && "
                f"[ ! -e {shlex.quote(str(replacement_marker))} ]; then\n"
                + mutation
                + f"    /usr/bin/touch {shlex.quote(str(replacement_marker))}\n"
                + "fi\n"
                + "exit \"${status}\"\n"
            )
            hook.chmod(0o755)
            environment["PATH"] = str(hook_directory) + os.pathsep + environment.get("PATH", "")
        return subprocess.run(
            ["/bin/sh", str(SCRIPT)],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def seed_packaged_pair(self):
        self.resources.mkdir(parents=True, exist_ok=True)
        for name in RESOURCE_NAMES:
            self.resource_paths[name].write_bytes(f"stale {name}".encode())

    def assert_no_packaged_pair(self):
        for path in self.resource_paths.values():
            self.assertFalse(os.path.lexists(path), f"unexpected packaged artifact: {path.name}")

    def assert_packaged_pair_matches(self, pair):
        self.assertEqual(self.resource_paths["Pokedex.sqlite"].read_bytes(), pair["legacy"].read_bytes())
        self.assertEqual(self.resource_paths["PokemonReference.sqlite"].read_bytes(), pair["native"].read_bytes())
        self.assertEqual(self.resource_paths["CatalogPair.json"].read_bytes(), pair["descriptor"].read_bytes())

    def write_descriptor(self, pair, contents):
        pair["descriptor"].write_text(json.dumps(contents, sort_keys=True, separators=(",", ":")) + "\n")
        pair["descriptor_sha256"] = self.digest(pair["descriptor"])

    def test_explicit_pair_is_packaged_without_changing_any_selected_source(self):
        self.source_directory.mkdir(parents=True)
        self.source_database.write_bytes(b"unselected developer database")
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")
        source_bytes = {path: path.read_bytes() for path in (pair["legacy"], pair["native"], pair["descriptor"])}

        result = self.run_copy_phase(pair)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_packaged_pair_matches(pair)
        self.assertEqual({path: path.read_bytes() for path in source_bytes}, source_bytes)
        self.assertEqual(self.source_database.read_bytes(), b"unselected developer database")

    def test_missing_explicit_legacy_artifact_fails_without_fallback_or_stale_pair(self):
        self.source_directory.mkdir(parents=True)
        self.source_database.write_bytes(b"unselected developer database")
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")
        candidate.unlink()
        self.seed_packaged_pair()

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()
        self.assertEqual(self.source_database.read_bytes(), b"unselected developer database")

    def test_each_missing_explicit_pair_path_or_digest_is_rejected(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")

        for key in PAIR_ENVIRONMENT:
            with self.subTest(missing=key):
                self.seed_packaged_pair()
                result = self.run_copy_phase(pair, unset=(key,))
                self.assertNotEqual(result.returncode, 0)
                self.assert_no_packaged_pair()

    def test_relative_explicit_path_rejects_and_clears_previous_packaged_pair(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")
        self.seed_packaged_pair()

        result = self.run_copy_phase(pair, path_overrides={"legacy_path": "candidate/Pokedex.sqlite"})

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_two_valid_same_input_pairs_reject_cross_generation_selection(self):
        first_legacy = self.root / "first/Pokedex.sqlite"
        second_legacy = self.root / "second/Pokedex.sqlite"
        self.make_legacy_store(first_legacy)
        self.make_legacy_store(second_legacy)
        first = self.make_pair(first_legacy, self.root / "first/pair")
        second = self.make_pair(second_legacy, self.root / "second/pair")

        self.assertEqual(first["input_identity"], second["input_identity"])
        self.assertNotEqual(first["generation_id"], second["generation_id"])
        for pair in (first, second):
            selected = self.run_copy_phase(pair)
            self.assertEqual(selected.returncode, 0, selected.stderr)
            self.assert_packaged_pair_matches(pair)

        mixed = dict(first)
        mixed["native"] = second["native"]
        mixed["native_sha256"] = second["native_sha256"]
        self.seed_packaged_pair()

        result = self.run_copy_phase(mixed)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_copy_failure_after_legacy_install_clears_pair_ready_marker(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")
        self.seed_packaged_pair()
        self.resource_paths["PokemonReference.sqlite"].unlink()
        self.resource_paths["PokemonReference.sqlite"].mkdir()

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.resource_paths["CatalogPair.json"].exists())
        self.assertFalse(self.resource_paths["Pokedex.sqlite"].exists())
        self.assertTrue(self.resource_paths["PokemonReference.sqlite"].is_dir())

    def test_mixed_generation_descriptor_is_rejected(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(
            candidate,
            self.root / "candidate/pair",
            native_generation_id="different-generation",
        )
        self.seed_packaged_pair()

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_legacy_store_uuid_must_match_pair_generation(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair", generation_id="different-generation")

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_native_metadata_with_a_different_input_identity_is_rejected(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(
            candidate,
            self.root / "candidate/pair",
            native_input_identity="0" * 64,
        )

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_unsupported_native_schema_version_is_rejected_before_packaging(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(
            candidate,
            self.root / "candidate/pair",
            native_schema_version=4,
        )

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_symlinked_product_resource_directory_is_removed_without_following_it(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")
        self.resources.parent.mkdir(parents=True)
        redirected = self.root / "redirected-resources"
        redirected.mkdir()
        sentinel = redirected / "CatalogPair.json"
        sentinel.write_bytes(b"must not be removed through a symlink")
        self.resources.symlink_to(redirected, target_is_directory=True)

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsafe catalog resource directory", result.stderr)
        self.assertEqual(sentinel.read_bytes(), b"must not be removed through a symlink")
        self.assertFalse(os.path.lexists(self.resources))

    def test_symlinked_build_root_invalidates_stale_packaged_pair(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")

        physical_build_directory = self.root / "physical-build"
        self.target_build_directory = physical_build_directory
        self.resources = physical_build_directory / RESOURCE_DIRECTORY
        self.resource_paths = {name: self.resources / name for name in RESOURCE_NAMES}
        self.seed_packaged_pair()

        linked_build_directory = self.root / "linked-build"
        linked_build_directory.symlink_to(physical_build_directory, target_is_directory=True)
        self.target_build_directory = linked_build_directory
        self.resources = linked_build_directory / RESOURCE_DIRECTORY
        self.resource_paths = {name: self.resources / name for name in RESOURCE_NAMES}

        result = self.run_copy_phase(pair, path_overrides={"legacy_path": "relative/Pokedex.sqlite"})

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(linked_build_directory.is_symlink())
        self.assert_no_packaged_pair()

    def test_descriptor_rejects_artifact_byte_size_drift(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")
        pair["contents"]["artifacts"]["native"]["bytes"] += 1
        self.write_descriptor(pair, pair["contents"])

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_native_source_changed_after_descriptor_creation_is_rejected(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")
        pair["native"].write_bytes(pair["native"].read_bytes() + b"changed")

        result = self.run_copy_phase(pair)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_wrong_descriptor_digest_is_rejected(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair = self.make_pair(candidate, self.root / "candidate/pair")

        result = self.run_copy_phase(pair, expected_descriptor_hash="0" * 64)

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_source_directory_replacement_after_validation_is_rejected(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair_directory = self.root / "candidate/pair"
        pair = self.make_pair(candidate, pair_directory)
        self.seed_packaged_pair()

        result = self.run_copy_phase(
            pair,
            replace_source_directory_after_validation=pair_directory,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pair descriptor source directory changed after validation", result.stderr)
        self.assert_no_packaged_pair()
        self.assertTrue(pair["descriptor"].is_file())

    def test_descriptor_change_after_validation_is_rejected_without_directory_replacement(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair_directory = self.root / "candidate/pair"
        pair = self.make_pair(candidate, pair_directory)
        self.seed_packaged_pair()
        source_directory_identity = (pair_directory.stat().st_dev, pair_directory.stat().st_ino)

        result = self.run_copy_phase(
            pair,
            mutate_file_after_validation=pair["descriptor"],
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CatalogPair.json changed after pair validation", result.stderr)
        self.assert_no_packaged_pair()
        self.assertEqual(
            (pair_directory.stat().st_dev, pair_directory.stat().st_ino),
            source_directory_identity,
        )

    def test_catalog_change_after_validation_is_rejected_without_directory_replacement(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        pair_directory = self.root / "candidate/pair"
        pair = self.make_pair(candidate, pair_directory)
        self.seed_packaged_pair()
        source_directory_identity = (pair_directory.stat().st_dev, pair_directory.stat().st_ino)

        result = self.run_copy_phase(
            pair,
            mutate_file_after_validation=pair["native"],
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PokemonReference.sqlite changed after pair validation", result.stderr)
        self.assert_no_packaged_pair()
        self.assertEqual(
            (pair_directory.stat().st_dev, pair_directory.stat().st_ino),
            source_directory_identity,
        )

    def test_native_artifact_must_keep_its_expected_name_and_format(self):
        candidate = self.root / "candidate/Pokedex.sqlite"
        self.make_legacy_store(candidate)
        for field, value in (("fileName", "Pokedex.sqlite"), ("format", "CoreData")):
            with self.subTest(field=field):
                pair = self.make_pair(candidate, self.root / "candidate" / field)
                pair["contents"]["artifacts"]["native"][field] = value
                self.write_descriptor(pair, pair["contents"])

                result = self.run_copy_phase(pair)

                self.assertNotEqual(result.returncode, 0)
                self.assert_no_packaged_pair()

    def test_repeated_build_replaces_the_whole_pair_when_generation_changes(self):
        first_candidate = self.root / "first/Pokedex.sqlite"
        second_candidate = self.root / "second/Pokedex.sqlite"
        self.make_legacy_store(first_candidate)
        self.make_legacy_store(second_candidate)
        first = self.make_pair(first_candidate, self.root / "first/pair")
        second = self.make_pair(second_candidate, self.root / "second/pair")
        self.assertNotEqual(first["generation_id"], second["generation_id"])

        first_result = self.run_copy_phase(first)
        second_result = self.run_copy_phase(second)

        self.assertEqual(first_result.returncode, 0, first_result.stderr)
        self.assertEqual(second_result.returncode, 0, second_result.stderr)
        self.assert_packaged_pair_matches(second)
        installed = json.loads(self.resource_paths["CatalogPair.json"].read_text())
        self.assertEqual(installed["generationID"], second["generation_id"])

    def test_selected_store_with_a_sidecar_is_rejected_before_copy(self):
        current = self.make_legacy_store(self.source_database)
        self.resources.mkdir(parents=True, exist_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = Path(str(self.source_database) + suffix)
                sidecar.touch()
                self.resource_paths["Pokedex.sqlite"].write_bytes(current)
                result = self.run_copy_phase()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.resource_paths["Pokedex.sqlite"].exists())
                self.assertTrue(sidecar.exists())
                sidecar.unlink()

    def test_reused_resource_directory_rejects_regular_and_broken_destination_sidecars(self):
        legacy = self.make_legacy_store(self.source_database)
        self.resources.mkdir(parents=True, exist_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            for matching in (False, True):
                for broken_link in (False, True):
                    with self.subTest(suffix=suffix, matching=matching, broken_link=broken_link):
                        self.resource_paths["Pokedex.sqlite"].write_bytes(legacy if matching else b"previous product")
                        sidecar = Path(str(self.resource_paths["Pokedex.sqlite"]) + suffix)
                        if broken_link:
                            sidecar.symlink_to(self.root / "missing-sidecar")
                        else:
                            sidecar.write_bytes(b"stale product sidecar")
                        result = self.run_copy_phase()
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("Packaged legacy catalog has a SQLite sidecar", result.stderr)
                        self.assert_no_packaged_pair()

    def test_no_override_keeps_the_ordinary_source_pair_behavior(self):
        ordinary = self.make_legacy_store(self.source_database)

        result = self.run_copy_phase()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.resource_paths["Pokedex.sqlite"].read_bytes(), ordinary)
        self.assertEqual(self.resource_paths["PokemonReference.sqlite"].read_bytes(),
                         (self.source_directory / "PokemonReference.sqlite").read_bytes())
        self.assertEqual(self.resource_paths["CatalogPair.json"].read_bytes(),
                         (self.source_directory / "CatalogPair.json").read_bytes())

    def test_ordinary_resource_rejects_the_same_entities_with_a_different_attribute_hash(self):
        current = self.make_legacy_store(self.source_database, changed_attribute=True)
        self.resources.mkdir(parents=True)
        self.resource_paths["Pokedex.sqlite"].write_bytes(current)

        result = self.run_copy_phase()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Incompatible Pokedex model version hash", result.stderr)
        self.assert_no_packaged_pair()
        self.assertEqual(self.source_database.read_bytes(), current)

    def test_old_verified_digest_rejects_another_complete_cached_resource(self):
        first_candidate = self.root / "first/Pokedex.sqlite"
        second_candidate = self.root / "second/Pokedex.sqlite"
        first = self.make_legacy_store(first_candidate)
        self.make_legacy_store(second_candidate)
        pair = self.make_pair(second_candidate, self.root / "second/pair")

        result = self.run_copy_phase(pair, expected_legacy_hash=hashlib.sha256(first).hexdigest())

        self.assertNotEqual(result.returncode, 0)
        self.assert_no_packaged_pair()

    def test_tooling_skip_is_preserved_when_no_candidate_override_is_selected(self):
        self.resource_paths["Pokedex.sqlite"].parent.mkdir(parents=True, exist_ok=True)
        for path in self.resource_paths.values():
            path.write_bytes(b"stale resource")

        result = self.run_copy_phase(skip_check=True)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_packaged_pair()


if __name__ == "__main__":
    unittest.main()
