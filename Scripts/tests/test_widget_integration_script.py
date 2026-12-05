import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "run-widget-integration-test.sh"
SIMULATOR_ID = "A2CFE618-12AB-4937-B260-5CE009AC93E3"
TEMPLATE_SIMULATOR_ID = "79D23E2C-8A63-4A8F-B0C3-37E3548A3993"
SIMULATOR_RUN_TOKEN = "C4E5003D-9B74-4D90-80E4-48F0C3E110A7"
SIMULATOR_NAME = f"PikaDex Widget Integration Disposable {SIMULATOR_RUN_TOKEN}"
SIMULATOR_DEVICE_TYPE = "com.apple.CoreSimulator.SimDeviceType.iPhone-17"
SIMULATOR_RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-27-0"


class WidgetIntegrationScriptTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(
            prefix="pikadex-widget-integration-tests-"
        )
        self.root = Path(self.temporary_directory.name)
        self.fake_bin = self.root / "bin"
        self.fake_bin.mkdir()
        self._install_fake("uuidgen", f'print("{SIMULATOR_RUN_TOKEN}")\n')
        self._install_fake(
            "xcodebuild",
            """
import json
import os
import sys

with open(os.environ["FAKE_XCODEBUILD_ARGS"], "w", encoding="utf-8") as output:
    json.dump(sys.argv[1:], output)
with open(os.environ["FAKE_XCODEBUILD_ENV"], "w", encoding="utf-8") as output:
    json.dump({key: os.environ.get(key) for key in (
        "PIKADEX_TEST_PROFILE", "PIKADEX_TEST_PROFILE_TOKEN",
        "PIKADEX_TEST_SIMULATOR_NAME", "PIKADEX_TEST_SIMULATOR_UDID",
        "PIKADEX_WIDGET_TEST_SIMULATOR_NAME", "PIKADEX_WIDGET_TEST_SIMULATOR_UDID"
    )}, output)
sys.exit(int(os.environ.get("FAKE_XCODEBUILD_STATUS", "0")))
""",
        )
        self._install_fake(
            "xcrun",
            f"""
import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_XCRUN_LOG"], "a", encoding="utf-8") as output:
    output.write(json.dumps(args) + "\\n")

state_path = os.environ["FAKE_XCRUN_STATE"]
try:
    with open(state_path, encoding="utf-8") as source:
        state = json.load(source)
except FileNotFoundError:
    state = {{}}

if args in (["simctl", "list", "devices", "available", "--json"], ["simctl", "list", "devices", "--json"]):
    devices = [{{
        "name": "iPhone 17",
        "udid": "{TEMPLATE_SIMULATOR_ID}",
        "deviceTypeIdentifier": "{SIMULATOR_DEVICE_TYPE}",
        "isAvailable": True
    }}]
    if state.get("createdName"):
        if os.environ.get("FAKE_RENAME_AFTER_TEST") and os.path.exists(os.environ["FAKE_XCODEBUILD_ARGS"]):
            state["createdName"] = "Changed after verification"
        devices.append({{
            "name": os.environ.get("FAKE_OBSERVED_NAME", state["createdName"]),
            "udid": "{SIMULATOR_ID}",
            "deviceTypeIdentifier": state["deviceType"],
            "isAvailable": True
        }})
    print(json.dumps({{"devices": {{"{SIMULATOR_RUNTIME}": devices}}}}))
elif args[:2] == ["simctl", "create"]:
    state["createdName"] = args[2]
    state["deviceType"] = args[3]
    state["runtime"] = args[4]
    with open(state_path, "w", encoding="utf-8") as output:
        json.dump(state, output)
    print(os.environ.get("FAKE_RETURNED_ID", "{SIMULATOR_ID}"))
    sys.exit(int(os.environ.get("FAKE_CREATE_STATUS", "0")))
elif args[:2] == ["simctl", "getenv"]:
    if args[-1] in ("SIMULATOR_DEVICE_NAME", "SIMULATOR_UDID"):
        print("")
elif args[:2] == ["simctl", "spawn"]:
    operation = args[3:5]
    if operation == ["launchctl", "setenv"]:
        if args[5] not in ("SIMULATOR_DEVICE_NAME", "SIMULATOR_UDID"):
            state[args[5]] = args[6]
            with open(state_path, "w", encoding="utf-8") as output:
                json.dump(state, output)
    elif operation == ["launchctl", "getenv"]:
        print(state.get(args[5], ""))
elif args[:2] == ["simctl", "delete"]:
    sys.exit(int(os.environ.get("FAKE_DELETE_STATUS", "0")))
elif args[:1] == ["xcresulttool"]:
    print(json.dumps({{"result": "Passed", "passedTests": 1, "failedTests": 0, "skippedTests": 0}}))
""",
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def _install_fake(self, name, body):
        path = self.fake_bin / name
        path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def _case(self, name):
        case = self.root / name
        case.mkdir()
        evidence = case / "evidence"
        derived_data = case / "DerivedData"
        cloned_packages = case / "PinnedPackages"
        database = case / "candidate.sqlite"
        database.write_bytes(b"candidate database fixture")
        return case, evidence, derived_data, cloned_packages, database

    def _run(
        self,
        case,
        evidence,
        *extra_arguments,
        database=None,
        xcodebuild_status=0,
        simulator_destination=None,
        simulator_create_status=0,
    ):
        environment = os.environ.copy()
        environment.pop("PIKADEX_SIMULATOR_DESTINATION", None)
        environment["PATH"] = str(self.fake_bin) + os.pathsep + environment["PATH"]
        environment["FAKE_XCODEBUILD_ARGS"] = str(case / "xcodebuild-args.json")
        environment["FAKE_XCODEBUILD_ENV"] = str(case / "xcodebuild-env.json")
        environment["FAKE_XCODEBUILD_STATUS"] = str(xcodebuild_status)
        environment["FAKE_CREATE_STATUS"] = str(simulator_create_status)
        environment["FAKE_XCRUN_LOG"] = str(case / "xcrun.jsonl")
        environment["FAKE_XCRUN_STATE"] = str(case / "xcrun-state.json")
        environment["FAKE_SIMULATOR_NAME"] = SIMULATOR_NAME
        if simulator_destination is not None:
            environment["PIKADEX_SIMULATOR_DESTINATION"] = simulator_destination
        if database is None:
            environment.pop("PIKADEX_GENERATED_DATABASE_PATH", None)
        else:
            environment["PIKADEX_GENERATED_DATABASE_PATH"] = str(database)

        return subprocess.run(
            ["bash", str(SCRIPT), str(evidence), *(str(value) for value in extra_arguments)],
            capture_output=True,
            text=True,
            env=environment,
            check=False,
        )

    def _xcodebuild_arguments(self, case):
        path = case / "xcodebuild-args.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def _xcrun_calls(self, case):
        path = case / "xcrun.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def _assert_simulator_deleted(self, case):
        deletes = [
            call
            for call in self._xcrun_calls(case)
            if call[:2] == ["simctl", "delete"]
        ]
        self.assertEqual(deletes, [["simctl", "delete", SIMULATOR_ID]])

    def test_legacy_one_argument_keeps_xcodebuild_resolution_behavior(self):
        case, evidence, _, _, database = self._case("legacy")

        result = self._run(case, evidence, database=database)

        self.assertEqual(result.returncode, 0, result.stderr)
        arguments = self._xcodebuild_arguments(case)
        for flag in (
            "-disableAutomaticPackageResolution",
            "-onlyUsePackageVersionsFromResolvedFile",
            "-skipPackageUpdates",
            "-clonedSourcePackagesDirPath",
        ):
            self.assertNotIn(flag, arguments)
        self.assertFalse(any(value.startswith("PIKADEX_GENERATED_DATABASE_PATH=") for value in arguments))
        self.assertEqual(
            arguments[arguments.index("-derivedDataPath") + 1],
            str((evidence / "DerivedData").resolve()),
        )
        self.assertEqual(arguments[arguments.index("-scheme") + 1], "UserJourneyUITests")
        create = next(call for call in self._xcrun_calls(case) if call[:2] == ["simctl", "create"])
        self.assertEqual(create[2:], [SIMULATOR_NAME, SIMULATOR_DEVICE_TYPE, SIMULATOR_RUNTIME])
        propagated = json.loads((case / "xcodebuild-env.json").read_text(encoding="utf-8"))
        self.assertEqual(propagated["PIKADEX_TEST_PROFILE"], "isolated")
        self.assertEqual(propagated["PIKADEX_TEST_PROFILE_TOKEN"], SIMULATOR_RUN_TOKEN)
        self.assertEqual(propagated["PIKADEX_TEST_SIMULATOR_NAME"], SIMULATOR_NAME)
        self.assertEqual(propagated["PIKADEX_TEST_SIMULATOR_UDID"], SIMULATOR_ID)
        self.assertEqual(propagated["PIKADEX_WIDGET_TEST_SIMULATOR_UDID"], SIMULATOR_ID)
        simulator_environment = json.loads((case / "xcrun-state.json").read_text(encoding="utf-8"))
        self.assertNotIn("SIMULATOR_DEVICE_NAME", simulator_environment)
        self.assertNotIn("SIMULATOR_UDID", simulator_environment)
        self.assertEqual(simulator_environment["PIKADEX_TEST_PROFILE_TOKEN"], SIMULATOR_RUN_TOKEN)
        self._assert_simulator_deleted(case)

    def test_widget_test_uses_inventory_identity_when_simulator_environment_is_unavailable(self):
        case, evidence, _, _, database = self._case("inventory-identity")

        result = self._run(case, evidence, database=database)

        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self._xcrun_calls(case)
        self.assertFalse(any(call[:2] == ["simctl", "getenv"] for call in calls))
        simulator_environment = json.loads((case / "xcrun-state.json").read_text(encoding="utf-8"))
        self.assertNotIn("SIMULATOR_DEVICE_NAME", simulator_environment)
        self.assertNotIn("SIMULATOR_UDID", simulator_environment)
        self.assertEqual(simulator_environment["PIKADEX_TEST_SIMULATOR_UDID"], SIMULATOR_ID)

    def test_host_simulator_destination_does_not_leak_into_default_script_run(self):
        case, evidence, _, _, database = self._case("host-destination")

        with patch.dict(
            os.environ,
            {"PIKADEX_SIMULATOR_DESTINATION": f"platform=iOS Simulator,id={SIMULATOR_ID}"},
        ):
            result = self._run(case, evidence, database=database)

        self.assertEqual(result.returncode, 0, result.stderr)
        create = next(call for call in self._xcrun_calls(case) if call[:2] == ["simctl", "create"])
        self.assertEqual(create[3:], [SIMULATOR_DEVICE_TYPE, SIMULATOR_RUNTIME])

    def test_explicit_destination_override_selects_its_device_template(self):
        case, evidence, _, _, database = self._case("destination-override")

        result = self._run(
            case,
            evidence,
            database=database,
            simulator_destination=f"platform=iOS Simulator,id={TEMPLATE_SIMULATOR_ID}",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        create = next(call for call in self._xcrun_calls(case) if call[:2] == ["simctl", "create"])
        self.assertEqual(create[3:], [SIMULATOR_DEVICE_TYPE, SIMULATOR_RUNTIME])

    def test_explicit_inputs_bind_database_and_pinned_package_checkout(self):
        case, evidence, derived_data, cloned_packages, database = self._case("explicit")

        result = self._run(
            case,
            evidence,
            derived_data,
            cloned_packages,
            database=database,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        arguments = self._xcodebuild_arguments(case)
        for flag in (
            "-disableAutomaticPackageResolution",
            "-onlyUsePackageVersionsFromResolvedFile",
            "-skipPackageUpdates",
        ):
            self.assertIn(flag, arguments)
        self.assertEqual(
            arguments[arguments.index("-derivedDataPath") + 1],
            str(derived_data.resolve()),
        )
        self.assertEqual(
            arguments[arguments.index("-clonedSourcePackagesDirPath") + 1],
            str(cloned_packages.resolve()),
        )
        self.assertIn(
            f"PIKADEX_GENERATED_DATABASE_PATH={database.resolve()}",
            arguments,
        )
        self._assert_simulator_deleted(case)

    def test_external_derived_data_defaults_to_its_checked_source_packages_directory(self):
        case, evidence, derived_data, _, database = self._case("implicit-packages")
        source_packages = derived_data / "SourcePackages"

        result = self._run(case, evidence, derived_data, database=database)

        self.assertEqual(result.returncode, 0, result.stderr)
        arguments = self._xcodebuild_arguments(case)
        self.assertEqual(
            arguments[arguments.index("-clonedSourcePackagesDirPath") + 1],
            str(source_packages.resolve()),
        )
        self._assert_simulator_deleted(case)

    def test_symlinked_implicit_source_packages_root_is_rejected(self):
        case, evidence, derived_data, _, database = self._case("symlinked-packages")
        derived_data.mkdir()
        (derived_data / "SourcePackages").symlink_to(SCRIPT.parents[2], target_is_directory=True)

        result = self._run(case, evidence, derived_data, database=database)

        self.assertEqual(result.returncode, 73, result.stderr)
        self.assertIn("Cloned package checkout", result.stderr)
        self.assertEqual(self._xcrun_calls(case), [])
        self.assertFalse(evidence.exists())

    def test_package_and_database_path_conflicts_are_rejected(self):
        case, evidence, derived_data, _, database = self._case("conflicting-packages")
        nested_packages = derived_data / "Packages"

        result = self._run(
            case,
            evidence,
            derived_data,
            nested_packages,
            database=database,
        )

        self.assertEqual(result.returncode, 73, result.stderr)
        self.assertIn("must not overlap", result.stderr)
        self.assertEqual(self._xcrun_calls(case), [])

    def test_database_inside_implicit_source_packages_is_rejected(self):
        case, evidence, derived_data, _, _ = self._case("database-overlap")
        source_packages = derived_data / "SourcePackages"
        source_packages.mkdir(parents=True)
        database = source_packages / "candidate.sqlite"
        database.write_bytes(b"candidate database fixture")

        result = self._run(case, evidence, derived_data, database=database)

        self.assertEqual(result.returncode, 73, result.stderr)
        self.assertIn("must not overlap", result.stderr)
        self.assertEqual(self._xcrun_calls(case), [])

    def test_explicit_invocation_requires_candidate_database(self):
        case, evidence, derived_data, cloned_packages, _ = self._case("missing-database")

        result = self._run(case, evidence, derived_data, cloned_packages)

        self.assertEqual(result.returncode, 73, result.stderr)
        self.assertIn("PIKADEX_GENERATED_DATABASE_PATH", result.stderr)
        self.assertEqual(self._xcrun_calls(case), [])

    def test_xcodebuild_failure_is_propagated_and_simulator_is_removed(self):
        case, evidence, derived_data, cloned_packages, database = self._case("build-failure")

        result = self._run(
            case,
            evidence,
            derived_data,
            cloned_packages,
            database=database,
            xcodebuild_status=42,
        )

        self.assertEqual(result.returncode, 42, result.stderr)
        self._assert_simulator_deleted(case)

    def test_cleanup_rechecks_identity_after_test_execution(self):
        case, evidence, _, _, database = self._case("changed-after-boot")
        with patch.dict(os.environ, {"FAKE_RENAME_AFTER_TEST": "1"}):
            result = self._run(case, evidence, database=database, xcodebuild_status=42)
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn("Could not safely remove", result.stderr)
        self.assertFalse(any(args[:2] == ["simctl", "delete"] for args in self._xcrun_calls(case)))

    def test_unproven_create_identity_is_never_booted_or_deleted(self):
        for case_name, overrides, status in (
            ("failed-unrelated", {"FAKE_RETURNED_ID": TEMPLATE_SIMULATOR_ID}, 42),
            ("success-unrelated", {"FAKE_RETURNED_ID": TEMPLATE_SIMULATOR_ID}, 0),
            ("wrong-name", {"FAKE_OBSERVED_NAME": "Owner Simulator"}, 0),
        ):
            with self.subTest(case=case_name), patch.dict(os.environ, overrides):
                case, evidence, _, _, database = self._case(case_name)
                result = self._run(case, evidence, database=database, simulator_create_status=status)
                self.assertNotEqual(result.returncode, 0)
                actions = [args[1] for args in self._xcrun_calls(case) if args[0] == "simctl"]
                self.assertFalse({"boot", "delete", "spawn"}.intersection(actions))

    def test_simulator_creation_failure_removes_a_returned_device_identity(self):
        case, evidence, _, _, database = self._case("simulator-create-failure")

        result = self._run(case, evidence, database=database, simulator_create_status=42)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not create the disposable simulator", result.stderr)
        self.assertEqual(self._xcodebuild_arguments(case), [])
        self._assert_simulator_deleted(case)


if __name__ == "__main__":
    unittest.main()
