import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Scripts import release_verification as verification


TEMPLATE_IDENTIFIER = "A2CFE618-12AB-4937-B260-5CE009AC93E3"
DISPOSABLE_IDENTIFIER = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-27-0"
DEVICE_TYPE = "com.apple.CoreSimulator.SimDeviceType.iPhone-17"


class SimulatorDestinationTests(unittest.TestCase):
    def test_required_user_journey_suite_is_a_shared_disposable_ui_target(self):
        configuration = verification._load_config()
        required = set(configuration["requiredSuites"])

        self.assertTrue(
            {
                "Modules",
                "PokedexTests",
                "PokedexConcurrencyTests",
                "DatabasePipelineTests",
                "UserJourneyUITests",
            }.issubset(required)
        )
        suite = next(item for item in configuration["suites"] if item["name"] == "UserJourneyUITests")
        self.assertEqual(suite["scheme"], "UserJourneyUITests")
        self.assertEqual(suite["targetName"], "PokedexUITests")
        self.assertEqual(suite["platform"], "ios-simulator")
        self.assertIs(suite["disposableSimulator"], True)

    def test_destination_resolves_unique_runtime_and_device_type(self):
        descriptor = verification.resolve_simulator_descriptor(
            "platform=iOS Simulator,name=iPhone 17,OS=27.0",
            {
                "devices": {
                    RUNTIME: [
                        {
                            "name": "iPhone 17",
                            "udid": TEMPLATE_IDENTIFIER,
                            "deviceTypeIdentifier": DEVICE_TYPE,
                            "isAvailable": True,
                        }
                    ]
                }
            },
        )

        self.assertEqual(descriptor["identifier"], TEMPLATE_IDENTIFIER)
        self.assertEqual(descriptor["runtime"], RUNTIME)
        self.assertEqual(descriptor["deviceTypeIdentifier"], DEVICE_TYPE)

    def test_destination_rejects_ambiguous_and_unavailable_matches(self):
        inventory = {
            "devices": {
                RUNTIME: [
                    {"name": "iPhone 17", "udid": TEMPLATE_IDENTIFIER, "deviceTypeIdentifier": DEVICE_TYPE},
                    {"name": "iPhone 17", "udid": DISPOSABLE_IDENTIFIER, "deviceTypeIdentifier": DEVICE_TYPE},
                ]
            }
        }

        with self.assertRaisesRegex(verification.VerificationError, "resolved to 2"):
            verification.resolve_simulator_descriptor(
                "platform=iOS Simulator,name=iPhone 17,OS=27.0", inventory
            )

        inventory["devices"][RUNTIME][1]["isAvailable"] = False
        self.assertEqual(
            verification.resolve_simulator_descriptor(
                "platform=iOS Simulator,name=iPhone 17,OS=27.0", inventory
            )["identifier"],
            TEMPLATE_IDENTIFIER,
        )

        inventory["devices"][RUNTIME][0]["isAvailable"] = False
        with self.assertRaisesRegex(verification.VerificationError, "resolved to 0 available devices"):
            verification.resolve_simulator_descriptor(
                "platform=iOS Simulator,name=iPhone 17,OS=27.0", inventory
            )


class DisposableSimulatorLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(prefix="pikadex-disposable-simulator-")
        self.root = Path(self.temporary_directory.name) / "verification"
        self.evidence = self.root / "evidence"
        self.evidence.mkdir(parents=True)
        self.runner_work = self.root / "work"
        self.log = self.evidence / "simulator.log"
        self.log.touch()
        self.runner = object.__new__(verification.VerificationRunner)
        self.runner.root = self.root
        self.runner.evidence = self.evidence
        self.runner.work = self.runner_work
        self.runner.configuration = {
            "suites": [{"name": "UserJourneyUITests", "disposableSimulator": True}]
        }
        self.runner.simulator_info = {
            "name": "iPhone 17",
            "identifier": TEMPLATE_IDENTIFIER,
            "runtime": RUNTIME,
            "deviceTypeIdentifier": DEVICE_TYPE,
        }
        self.runner.simulator_destination = f"platform=iOS Simulator,id={TEMPLATE_IDENTIFIER}"
        self.runner.ui_simulator_destination = ""
        self.runner.ui_simulator_info = {}
        self.runner.ui_simulator_owner_token = None
        self.runner.ui_simulator_owner_path = self.evidence / "inventory" / "ui-simulator-ownership.json"
        self.runner.manifest = {"task": "verification test", "uiSimulatorOwnership": None}
        self.runner.provenance = {}
        self.runner.gates = {
            "disposable_simulator_provision": {"status": "running"},
            "disposable_simulator_cleanup": {"status": "not_run"},
        }
        self.runner.suite_records = {}
        self.runner.first_failure = None
        self.simulator_state = {"device": None, "launchEnvironment": {}, "calls": []}

    def tearDown(self):
        self.temporary_directory.cleanup()

    def _fake_simulator_command(self, command, **kwargs):
        args = command[2:]
        self.simulator_state["calls"].append(args)
        if args[:1] == ["create"] and (
            len(args) != 4
            or not args[1].startswith("PikaDex Test Disposable ")
            or args[2] != DEVICE_TYPE
            or args[3] != RUNTIME
        ):
            raise AssertionError("simctl create arguments do not match the expected separate values")
        if args[:1] == ["create"]:
            mode = self.simulator_state.get("createMode")
            if mode == "no_device_failure":
                return SimpleNamespace(returncode=1, stdout="", stderr="simctl create failed")
            self.simulator_state["device"] = {
                "name": args[1],
                "udid": DISPOSABLE_IDENTIFIER,
                "deviceTypeIdentifier": args[2],
                "state": "Shutdown",
            }
            if mode == "ambiguous_failure":
                self.simulator_state["extraDevices"] = [
                    {
                        "name": args[1],
                        "udid": "C4E0083A-34DF-4C59-8A2E-1E2B26B9BEE5",
                        "deviceTypeIdentifier": args[2],
                        "state": "Shutdown",
                    }
                ]
            if mode == "reported_failure":
                return SimpleNamespace(returncode=1, stdout="", stderr="simctl create failed after creation")
            if mode == "timeout_after_create":
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout", 0))
            if mode == "invalid_output":
                return SimpleNamespace(returncode=0, stdout="not-a-simulator-identifier\n", stderr="")
            return SimpleNamespace(returncode=0, stdout=f"{DISPOSABLE_IDENTIFIER}\n", stderr="")
        if args[:3] == ["list", "devices", "--json"]:
            devices = [] if self.simulator_state["device"] is None else [dict(self.simulator_state["device"])]
            devices.extend(dict(device) for device in self.simulator_state.get("extraDevices", []))
            inventory_devices = {RUNTIME: devices}
            if self.simulator_state.get("duplicateIdentifier"):
                inventory_devices["com.apple.CoreSimulator.SimRuntime.iOS-26-0"] = [
                    dict(self.simulator_state["device"])
                ]
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"devices": inventory_devices}),
                stderr="",
            )
        if args[:1] == ["boot"]:
            self.simulator_state["device"]["state"] = "Booted"
        elif args[:1] == ["bootstatus"]:
            pass
        elif args[:2] == ["spawn", DISPOSABLE_IDENTIFIER]:
            operation = args[2:4]
            if operation == ["launchctl", "setenv"]:
                if args[4] not in self.simulator_state.get("unretainedLaunchEnvironmentKeys", set()):
                    self.simulator_state["launchEnvironment"][args[4]] = args[5]
            elif operation == ["launchctl", "getenv"]:
                value = self.simulator_state["launchEnvironment"].get(args[4], "")
                return SimpleNamespace(returncode=0, stdout=value + "\n", stderr="")
        elif args[:1] == ["delete"]:
            self.simulator_state["device"] = None
        else:
            raise AssertionError(f"Unexpected simulator command: {args}")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def _provision(self):
        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            self.runner._provision_disposable_ui_simulator(self.log)

    def test_modules_gate_order_matches_shared_execution_plan(self):
        runner = self.runner
        runner.configuration = verification._load_config()
        names = runner._planned_gate_names()
        self.assertEqual(len(names), len(set(names)))
        plan = [name for name, _ in runner._suite_plan()]
        self.assertEqual(plan[:2], ["enumerate_Modules", "execute_Modules"])
        self.assertEqual(set(plan), {n for n in names if n.startswith(("enumerate_", "execute_",
                         "build_for_testing_")) or n == "disposable_simulator_provision"})
        self.assertEqual(plan.count("disposable_simulator_provision"), 1)

    def test_destination_discovery_records_nonzero_exit_without_adding_timeout(self):
        gate = "stage_handoff_validation"
        self.runner.gates[gate] = {"status": "running"}
        log = self.evidence / "logs" / f"{gate}.log"
        log.parent.mkdir()
        with patch.object(verification.subprocess, "run", return_value=SimpleNamespace(
            returncode=3, stdout="", stderr="unavailable"
        )) as run:
            with self.assertRaisesRegex(verification.VerificationError, "Unable to list"):
                self.runner._resolve_simulator(log)
        entry, = self.runner.gates[gate]["simulatorCommands"]
        self.assertEqual(entry["exitCode"], 3)
        self.assertIsNone(entry["timeoutSeconds"])
        self.assertNotIn("timeout", run.call_args.kwargs)

    def test_inventory_timeout_retains_original_failure_and_command_timing(self):
        gate = "disposable_simulator_provision"
        gate_log = self.evidence / "logs" / f"{gate}.log"
        gate_log.parent.mkdir()
        original = subprocess.TimeoutExpired(["simctl", "list"], 180)
        with patch.object(verification.subprocess, "run", side_effect=original):
            with self.assertRaises(verification.GateFailure) as failure:
                self.runner._simulator_inventory(gate_log)

        self.assertEqual(failure.exception.failure_kind, "infrastructure_unavailable")
        self.assertEqual(failure.exception.exit_code, 2)
        entry, = self.runner.gates[gate]["simulatorCommands"]
        self.assertEqual(entry["command"], ["/usr/bin/xcrun", "simctl", "list", "devices", "--json"])
        self.assertEqual(entry["timeoutSeconds"], 180)
        self.assertEqual(entry["outcome"], "timed_out")
        self.assertIsNone(entry["exitCode"])
        self.assertLessEqual(entry["startedAt"], entry["finishedAt"])

    def test_simulator_command_metadata_retains_the_last_sixteen_and_redacts_run_token(self):
        gate = "disposable_simulator_provision"
        gate_log = self.evidence / "logs" / f"{gate}.log"
        command = ["/usr/bin/xcrun", "simctl", "spawn", DISPOSABLE_IDENTIFIER,
                   "launchctl", "setenv", "PIKADEX_TEST_PROFILE_TOKEN", "secret"]
        for index in range(17):
            self.runner._record_simulator_command(
                gate_log, command, f"start-{index}", 0.25, 180, "completed", 0
            )
        record = self.runner.gates[gate]
        self.assertEqual(record["simulatorCommandsEvicted"], 1)
        self.assertEqual(len(record["simulatorCommands"]), 16)
        self.assertEqual(record["simulatorCommands"][0]["startedAt"], "start-1")
        self.assertEqual(record["simulatorCommands"][-1]["command"][-1], "<redacted>")
        self.assertEqual(command[-1], "secret")

    def test_provision_uses_resolved_runtime_and_type_and_sets_isolation(self):
        self._provision()

        create = next(call for call in self.simulator_state["calls"] if call[:1] == ["create"])
        self.assertEqual(create[2:], [DEVICE_TYPE, RUNTIME])
        self.assertTrue(create[1].startswith("PikaDex Test Disposable "))
        self.assertEqual(self.runner.simulator_destination, f"platform=iOS Simulator,id={TEMPLATE_IDENTIFIER}")
        self.assertEqual(self.runner.ui_simulator_destination, f"platform=iOS Simulator,id={DISPOSABLE_IDENTIFIER}")
        self.assertEqual(self.runner.ui_simulator_info["deviceTypeIdentifier"], DEVICE_TYPE)
        self.assertEqual(self.simulator_state["launchEnvironment"]["PIKADEX_TEST_PROFILE"], "isolated")
        self.assertEqual(
            self.simulator_state["launchEnvironment"]["PIKADEX_TEST_PROFILE_TOKEN"],
            self.runner.ui_simulator_owner_token,
        )
        self.assertNotIn("PIKADEX_TEST_RESET_TOKEN", self.simulator_state["launchEnvironment"])
        self.assertNotIn("SIMULATOR_UDID", self.simulator_state["launchEnvironment"])
        self.assertNotIn("SIMULATOR_DEVICE_NAME", self.simulator_state["launchEnvironment"])
        self.assertEqual(
            self.simulator_state["launchEnvironment"]["PIKADEX_TEST_SIMULATOR_UDID"],
            DISPOSABLE_IDENTIFIER,
        )
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "booted")
        self.assertEqual(ownership["deviceIdentifier"], DISPOSABLE_IDENTIFIER)

    def test_provision_does_not_require_simulator_udid_in_launchd(self):
        self.simulator_state["unretainedLaunchEnvironmentKeys"] = {"SIMULATOR_UDID"}

        self._provision()

        self.assertEqual(
            self.runner.ui_simulator_destination,
            f"platform=iOS Simulator,id={DISPOSABLE_IDENTIFIER}",
        )
        self.assertNotIn("PIKADEX_TEST_RESET_TOKEN", self.simulator_state["launchEnvironment"])
        self.assertNotIn("SIMULATOR_UDID", self.simulator_state["launchEnvironment"])
        self.assertEqual(
            self.simulator_state["launchEnvironment"]["PIKADEX_TEST_SIMULATOR_UDID"],
            DISPOSABLE_IDENTIFIER,
        )

    def test_xctest_and_simulator_receive_the_same_run_bound_profile_token(self):
        self._provision()

        environment = self.runner._disposable_ui_test_environment()

        self.assertEqual(environment["PIKADEX_TEST_PROFILE_TOKEN"], self.runner.ui_simulator_owner_token)
        self.assertEqual(
            self.simulator_state["launchEnvironment"]["PIKADEX_TEST_PROFILE_TOKEN"],
            environment["PIKADEX_TEST_PROFILE_TOKEN"],
        )

    def test_ui_build_verifies_packaged_catalog_before_compiled_enumeration(self):
        suite = next(item for item in verification._load_config()["suites"] if item["name"] == "UserJourneyUITests")
        self.runner.ui_simulator_destination = f"platform=iOS Simulator,id={DISPOSABLE_IDENTIFIER}"
        self.runner.ui_simulator_info = {"identifier": DISPOSABLE_IDENTIFIER}
        self.runner.derived_data = self.root / "DerivedData"
        self.runner.candidate = self.root / "candidate.sqlite"
        with patch.object(
            self.runner,
            "_reference_artifacts",
            return_value={
                "pair": {
                    "nativeSha256": "b" * 64,
                    "descriptorSha256": "c" * 64,
                }
            },
        ), patch.object(self.runner, "_require_process") as build, patch.object(
            self.runner, "_verify_packaged_candidate", side_effect=verification.GateFailure("hash mismatch", 2)
        ) as verify:
            with self.assertRaisesRegex(verification.GateFailure, "hash mismatch"):
                self.runner._enumerate_suite(suite, self.log)
        verify.assert_called_once_with(self.log, "ios-simulator", require_app_bundle=True)
        self.assertEqual(build.call_count, 1)
        args = build.call_args.args[0]
        self.assertIn("build-for-testing", args)
        self.assertIn(self.runner.ui_simulator_destination, args)
        self.assertNotIn("CODE_SIGNING_ALLOWED=NO", args)

    def test_installed_catalog_is_bound_to_ui_destination_and_validated_contents(self):
        self.runner.ui_simulator_info = {"identifier": DISPOSABLE_IDENTIFIER}
        bundle = self.root / "PikaDex.app"
        framework = bundle / "Frameworks/PokedexCore.framework"
        framework.mkdir(parents=True)
        catalog = framework / "Pokedex.sqlite"
        native_catalog = framework / "PokemonReference.sqlite"
        descriptor = framework / "CatalogPair.json"
        catalog.write_bytes(b"validated catalog")
        native_catalog.write_bytes(b"validated native catalog")
        generation_id = "fixture-generation"
        input_identity = "a" * 64
        pair = {
            "format": "PokedexCatalogPair",
            "schemaVersion": 1,
            "generationID": generation_id,
            "inputIdentity": input_identity,
            "artifacts": {
                "legacy": {
                    "fileName": "Pokedex.sqlite",
                    "format": "CoreData",
                    "sha256": verification.sha256_file(catalog),
                    "bytes": catalog.stat().st_size,
                    "generationID": generation_id,
                },
                "native": {
                    "fileName": "PokemonReference.sqlite",
                    "format": "PokemonReference",
                    "schemaVersion": 3,
                    "scope": verification.catalog_scope()["scope"],
                    "sha256": verification.sha256_file(native_catalog),
                    "bytes": native_catalog.stat().st_size,
                    "generationID": generation_id,
                },
            },
        }
        descriptor.write_text(json.dumps(pair, sort_keys=True), encoding="utf-8")
        for name in ("PokedexWidgetExtension", "TeamIntentHandler"):
            extension = bundle / "PlugIns" / f"{name}.appex"
            extension.mkdir(parents=True)
            (extension / name).touch()
        commands = SimpleNamespace(returncode=0, stdout="name @rpath/PokedexCore.framework/PokedexCore (offset 24)\npath @executable_path/../../Frameworks (offset 12)")
        expected = verification.sha256_file(catalog)
        with patch.object(self.runner, "_require_validated_candidate_hash", return_value=expected), patch.object(
            self.runner, "_run_simulator_command", return_value=str(bundle)
        ) as resolve, patch.object(verification.subprocess, "run", return_value=commands):
            self.runner._verify_installed_ui_catalog(self.log)
            resolve.assert_called_once_with(["get_app_container", DISPOSABLE_IDENTIFIER, "com.danielbyon.pokepedia", "app"], self.log)
            self.assertEqual(expected, self.runner.provenance["installedUICatalog"]["sha256"])
            shadow = extension / "Pokedex.sqlite"
            shadow.touch()
            with self.assertRaisesRegex(verification.GateFailure, "duplicate catalog"):
                self.runner._verify_installed_ui_catalog(self.log)
            shadow.unlink()
            with patch.object(commands, "stdout", ""):
                with self.assertRaisesRegex(verification.GateFailure, "linkage"):
                    self.runner._verify_installed_ui_catalog(self.log)
            catalog.write_bytes(b"another catalog")
            with self.assertRaises(verification.GateFailure):
                self.runner._verify_installed_ui_catalog(self.log)
            catalog.unlink()
            with self.assertRaises(verification.GateFailure):
                self.runner._verify_installed_ui_catalog(self.log)

    def test_cleanup_deletes_only_the_exact_recorded_device(self):
        self._provision()

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            self.runner._cleanup_disposable_ui_simulator(self.log)

        deletes = [call for call in self.simulator_state["calls"] if call[:1] == ["delete"]]
        self.assertEqual(deletes, [["delete", DISPOSABLE_IDENTIFIER]])
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "deleted")
        self.assertIsNone(self.simulator_state["device"])

    def test_cleanup_late_successful_delete_is_not_verified_or_retried(self):
        self._provision()
        now = [1000.0]
        deadline = 1560.0
        calls = []

        def command(arguments, log, timeout=180):
            calls.append((arguments, timeout))
            if arguments[:3] == ["list", "devices", "--json"]:
                now[0] += 20.0
                devices = [] if self.simulator_state["device"] is None else [self.simulator_state["device"]]
                return json.dumps({"devices": {RUNTIME: devices}})
            if arguments[:1] == ["delete"]:
                now[0] += 561.0
                self.simulator_state["device"] = None
                return ""
            self.fail(f"unexpected simulator command: {arguments}")

        with (
            patch.object(verification.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(self.runner, "_run_simulator_command", side_effect=command),
        ):
            with self.assertRaisesRegex(verification.GateFailure, "completed after"):
                self.runner._cleanup_disposable_ui_simulator(
                    self.log, deadline_monotonic=deadline
                )

        self.assertEqual([call[0][0] for call in calls], ["list", "delete"])
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "deleting")
        self.assertEqual(calls[1][1], 300.0)

    def test_cleanup_insufficient_verification_tail_does_not_issue_delete(self):
        self._provision()
        now = [1000.0]
        deadline = 1000.0 + 12 * 60
        calls = []

        def command(arguments, log, timeout=180):
            calls.append((arguments, timeout))
            if arguments[:3] == ["list", "devices", "--json"]:
                now[0] += timeout + 1.0
                devices = [] if self.simulator_state["device"] is None else [self.simulator_state["device"]]
                return json.dumps({"devices": {RUNTIME: devices}})
            self.fail(f"unexpected simulator command: {arguments}")

        with (
            patch.object(verification.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(self.runner, "_run_simulator_command", side_effect=command),
        ):
            with self.assertRaisesRegex(verification.GateFailure, "completed after"):
                self.runner._cleanup_disposable_ui_simulator(
                    self.log, deadline_monotonic=deadline
                )

        self.assertEqual([call[0][0] for call in calls], ["list"])
        self.assertIsNotNone(self.simulator_state["device"])
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "booted")

    def test_cleanup_refuses_delete_after_successful_inventory_consumes_verification_tail(self):
        self._provision()
        now = [1000.0]
        deadline = 1000.0 + 12 * 60
        inventory = {"devices": {RUNTIME: [dict(self.simulator_state["device"]) ]}}

        def inventory_with_processing_delay(*_args, **_kwargs):
            now[0] += 181.0
            return inventory

        with (
            patch.object(verification.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(self.runner, "_verified_simulator_inventory",
                         side_effect=inventory_with_processing_delay),
            patch.object(self.runner, "_run_simulator_command") as command,
        ):
            with self.assertRaisesRegex(verification.GateFailure, "Insufficient time remains"):
                self.runner._cleanup_disposable_ui_simulator(
                    self.log, deadline_monotonic=deadline
                )

        command.assert_not_called()
        self.assertIsNotNone(self.simulator_state["device"])
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "booted")

    def test_cleanup_restores_state_if_prelaunch_preparation_consumes_delete_reserve(self):
        self._provision()
        now = [1000.0]
        deadline = 1541.0
        inventory = {"devices": {RUNTIME: [dict(self.simulator_state["device"]) ]}}
        original_write = self.runner._write_ui_simulator_ownership

        def write_with_delay(record):
            original_write(record)
            if record.get("state") == "deleting":
                now[0] += 2.0

        with (
            patch.object(verification.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(self.runner, "_verified_simulator_inventory", return_value=inventory),
            patch.object(self.runner, "_write_ui_simulator_ownership", side_effect=write_with_delay),
            patch.object(self.runner, "_run_simulator_command") as command,
        ):
            with self.assertRaisesRegex(verification.GateFailure, "bounded simulator operation"):
                self.runner._cleanup_disposable_ui_simulator(
                    self.log, deadline_monotonic=deadline
                )

        command.assert_not_called()
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "booted")
        self.assertNotIn("deleteStartedAt", ownership)

    def test_cleanup_restores_state_if_deadline_expires_before_delete_invocation(self):
        self._provision()
        now = [1000.0]
        deadline = 1541.0
        inventory = {"devices": {RUNTIME: [dict(self.simulator_state["device"]) ]}}
        original_write = self.runner._write_ui_simulator_ownership

        def write_past_deadline(record):
            original_write(record)
            if record.get("state") == "deleting":
                now[0] = deadline

        with (
            patch.object(verification.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(self.runner, "_verified_simulator_inventory", return_value=inventory),
            patch.object(self.runner, "_write_ui_simulator_ownership", side_effect=write_past_deadline),
            patch.object(self.runner, "_run_simulator_command") as command,
        ):
            with self.assertRaisesRegex(verification.GateFailure, "deadline was reached"):
                self.runner._cleanup_disposable_ui_simulator(
                    self.log, deadline_monotonic=deadline
                )

        command.assert_not_called()
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "booted")
        self.assertNotIn("deleteStartedAt", ownership)

    def test_create_failure_recovers_and_cleans_device_without_passing_provision(self):
        self.simulator_state["createMode"] = "reported_failure"

        with self.assertRaisesRegex(verification.GateFailure, "exited with status 1"):
            self._provision()

        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "created")
        self.assertEqual(ownership["deviceIdentifier"], DISPOSABLE_IDENTIFIER)
        self.assertEqual(ownership["preexistingDevices"], [])

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNone(self.simulator_state["device"])
        self.assertTrue(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

    def test_invalid_create_output_recovers_exact_device_before_failing(self):
        self.simulator_state["createMode"] = "invalid_output"

        with self.assertRaisesRegex(verification.GateFailure, "invalid device identifier"):
            self._provision()

        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "created")
        self.assertEqual(ownership["deviceIdentifier"], DISPOSABLE_IDENTIFIER)

    def test_create_timeout_recovers_and_cleans_the_created_device(self):
        self.simulator_state["createMode"] = "timeout_after_create"

        with self.assertRaisesRegex(verification.GateFailure, "TimeoutExpired"):
            self._provision()

        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "created")
        self.assertEqual(ownership["deviceIdentifier"], DISPOSABLE_IDENTIFIER)

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNone(self.simulator_state["device"])

    def test_failed_create_without_device_remains_unresolved_and_never_deletes(self):
        self.simulator_state["createMode"] = "no_device_failure"

        with self.assertRaisesRegex(verification.GateFailure, "ownership recovery failed"):
            self._provision()

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.GateFailure, "resolved to 0 exact new devices"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNone(self.simulator_state["device"])
        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

    def test_failed_create_with_ambiguous_devices_leaves_all_untouched(self):
        self.simulator_state["createMode"] = "ambiguous_failure"

        with self.assertRaisesRegex(verification.GateFailure, "ownership recovery failed"):
            self._provision()

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.GateFailure, "resolved to 2 exact new devices"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNotNone(self.simulator_state["device"])
        self.assertEqual(len(self.simulator_state["extraDevices"]), 1)
        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

    def test_cleanup_recovers_incomplete_create_state_only_from_exact_new_device(self):
        self._provision()
        record = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        record["state"] = "creating"
        record["deviceIdentifier"] = None
        record["device"]["identifier"] = None
        self.runner._write_ui_simulator_ownership(record)

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNone(self.simulator_state["device"])
        self.assertTrue(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

    def _prepare_creating_cleanup_record(self):
        self._provision()
        record = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        record["state"] = "creating"
        record["deviceIdentifier"] = None
        record["device"]["identifier"] = None
        self.runner._write_ui_simulator_ownership(record)

    def test_cleanup_creating_state_completes_at_exact_720_second_entry_budget(self):
        self._prepare_creating_cleanup_record()
        now = [1000.0]
        deadline = 1000.0 + 12 * 60
        calls = []

        def command(arguments, log, timeout=180):
            now[0] += 1.0
            calls.append((arguments, timeout))
            if arguments[:3] == ["list", "devices", "--json"]:
                devices = [] if self.simulator_state["device"] is None else [dict(self.simulator_state["device"])]
                return json.dumps({"devices": {RUNTIME: devices}})
            if arguments[:1] == ["delete"]:
                self.simulator_state["device"] = None
                return ""
            self.fail(f"unexpected simulator command: {arguments}")

        with (
            patch.object(verification.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(self.runner, "_run_simulator_command", side_effect=command),
        ):
            self.runner._cleanup_disposable_ui_simulator(self.log, deadline_monotonic=deadline)

        self.assertEqual([call[0][0] for call in calls], ["list", "list", "delete", "list"])
        self.assertEqual(calls[0][1], 180.0)
        self.assertEqual(calls[2][1], 300.0)
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "deleted")
        self.assertEqual(ownership["deviceIdentifier"], DISPOSABLE_IDENTIFIER)
        self.assertIsNone(self.simulator_state["device"])

    def test_cleanup_creating_state_refuses_delete_if_slow_recovery_consumes_tail(self):
        self._prepare_creating_cleanup_record()
        now = [1000.0]
        deadline = 1000.0 + 12 * 60
        calls = []

        def command(arguments, log, timeout=180):
            now[0] += timeout
            calls.append((arguments, timeout))
            if arguments[:3] == ["list", "devices", "--json"]:
                devices = [] if self.simulator_state["device"] is None else [dict(self.simulator_state["device"])]
                return json.dumps({"devices": {RUNTIME: devices}})
            self.fail(f"unexpected simulator command: {arguments}")

        with (
            patch.object(verification.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(self.runner, "_run_simulator_command", side_effect=command),
        ):
            with self.assertRaisesRegex(verification.GateFailure, "Insufficient time remains"):
                self.runner._cleanup_disposable_ui_simulator(self.log, deadline_monotonic=deadline)

        self.assertEqual([call[0][0] for call in calls], ["list"])
        self.assertEqual(calls[0][1], 180.0)
        ownership = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        self.assertEqual(ownership["state"], "created")
        self.assertEqual(ownership["deviceIdentifier"], DISPOSABLE_IDENTIFIER)
        self.assertIsNotNone(self.simulator_state["device"])

    def test_cleanup_refuses_a_missing_owner_record_after_creation_started(self):
        self.runner.manifest["uiSimulatorOwnership"] = None

        with self.assertRaisesRegex(verification.GateFailure, "ownership proof is missing"):
            self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

    def test_cleanup_refuses_changed_or_ambiguous_device_identity(self):
        self._provision()
        self.simulator_state["device"]["name"] = "Owner Simulator"

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.GateFailure, "no longer matches"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))
        self.assertTrue(self.runner.ui_simulator_owner_path.exists())

    def test_cleanup_refuses_duplicate_live_device_identifiers(self):
        self._provision()
        self.simulator_state["duplicateIdentifier"] = True

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.GateFailure, "duplicate device identifiers"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))
        self.assertTrue(self.runner.ui_simulator_owner_path.exists())

    def test_cleanup_refuses_creation_intent_without_a_matching_new_device(self):
        self._provision()
        record = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        record["state"] = "creating"
        record["deviceIdentifier"] = None
        record["device"]["identifier"] = None
        self.runner._write_ui_simulator_ownership(record)
        self.simulator_state["device"] = None

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.GateFailure, "resolved to 0 exact new devices"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

    def test_cleanup_refuses_a_device_that_conflicts_with_deleted_evidence(self):
        self._provision()
        record = json.loads(self.runner.ui_simulator_owner_path.read_text(encoding="utf-8"))
        original_state = record["state"]
        original_identifier = record["deviceIdentifier"]
        record["state"] = "deleted"
        self.runner.ui_simulator_owner_path.write_text(json.dumps(record) + "\n", encoding="utf-8")

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.VerificationError, "does not match this verifier run"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        record["state"] = original_state
        record["deviceIdentifier"] = TEMPLATE_IDENTIFIER
        record["device"]["identifier"] = TEMPLATE_IDENTIFIER
        self.runner.ui_simulator_owner_path.write_text(json.dumps(record) + "\n", encoding="utf-8")

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.VerificationError, "does not match this verifier run"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNotNone(self.simulator_state["device"])
        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

        record["state"] = "deleted"
        record["deviceIdentifier"] = original_identifier
        record["device"]["identifier"] = original_identifier
        self.runner._write_ui_simulator_ownership(record)
        self.assertIsNotNone(self.simulator_state["device"])
        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

        record["deviceIdentifier"] = DISPOSABLE_IDENTIFIER
        record["device"]["identifier"] = DISPOSABLE_IDENTIFIER
        self.runner._write_ui_simulator_ownership(record)

        with patch.object(verification.subprocess, "run", side_effect=self._fake_simulator_command):
            with self.assertRaisesRegex(verification.GateFailure, "marks.*deleted.*still present"):
                self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNotNone(self.simulator_state["device"])
        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))

    def test_cleanup_refuses_missing_retained_proof_after_successful_creation(self):
        self._provision()
        self.runner.ui_simulator_owner_path.unlink()

        with self.assertRaisesRegex(verification.GateFailure, "ownership proof is missing"):
            self.runner._cleanup_disposable_ui_simulator(self.log)

        self.assertIsNotNone(self.simulator_state["device"])
        self.assertFalse(any(call[:1] == ["delete"] for call in self.simulator_state["calls"]))


class PythonRegressionGateTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(prefix="pikadex-python-regression-gate-")
        self.addCleanup(self.temporary_directory.cleanup)
        self.log = Path(self.temporary_directory.name) / "preflight.log"
        self.module_directory = Path(self.temporary_directory.name) / "modules"
        self.module_directory.mkdir()
        sys.path.insert(0, str(self.module_directory))
        self.addCleanup(self._remove_module_directory)

    def _remove_module_directory(self):
        if str(self.module_directory) in sys.path:
            sys.path.remove(str(self.module_directory))

    def _write_module(self, source):
        module_name = f"python_regression_fixture_{id(self):x}"
        module_path = self.module_directory / f"{module_name}.py"
        module_path.write_text(source, encoding="utf-8")
        self.addCleanup(sys.modules.pop, module_name, None)
        return module_name

    def _run_modules(self, module_names):
        runner = getattr(verification, "run_python_test_modules", None)
        self.assertTrue(callable(runner), "the shared Python test runner is not implemented")
        return runner(module_names, stream=io.StringIO())

    def test_python_runner_accepts_successful_module_and_reports_counts(self):
        module_name = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    def test_passes(self):\n"
            "        self.assertTrue(True)\n"
        )

        exit_code, summary = self._run_modules((module_name,))

        self.assertEqual(exit_code, 0)
        self.assertEqual(summary["discovered"], 1)
        self.assertEqual(summary["moduleCounts"], {module_name: 1})
        self.assertEqual(summary["executed"], 1)
        self.assertEqual(summary["skipped"], 0)

    def test_python_runner_prints_machine_readable_per_module_counts(self):
        module_name = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    def test_passes(self):\n"
            "        self.assertTrue(True)\n"
        )
        from Scripts import run_python_regression_tests

        output = io.StringIO()
        with patch.object(run_python_regression_tests, "PYTHON_REGRESSION_TEST_MODULES", (module_name,)):
            with redirect_stdout(output):
                exit_code = run_python_regression_tests.main()

        self.assertEqual(exit_code, 0)
        summary_line = next(
            line for line in output.getvalue().splitlines()
            if line.startswith("Python regression summary: ")
        )
        summary = json.loads(summary_line.partition(": ")[2])
        self.assertEqual(summary["moduleCounts"], {module_name: 1})
        self.assertEqual(summary["outcome"], "success")

    def test_python_runner_rejects_decorated_and_dynamic_skips(self):
        module_name = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    @unittest.skip('decorated skip')\n"
            "    def test_decorated_skip(self):\n"
            "        self.fail('must not run')\n"
            "    def test_dynamic_skip(self):\n"
            "        self.skipTest('runtime condition')\n"
        )

        exit_code, summary = self._run_modules((module_name,))

        self.assertEqual(exit_code, 1)
        self.assertEqual(summary["discovered"], 2)
        self.assertEqual(summary["executed"], 0)
        self.assertEqual(summary["skipped"], 2)

    def test_python_runner_rejects_a_required_module_with_no_tests(self):
        module_name = self._write_module("VALUE = 1\n")

        exit_code, summary = self._run_modules((module_name,))

        self.assertEqual(exit_code, 1)
        self.assertEqual(summary["discovered"], 0)
        self.assertEqual(summary["emptyModules"], [module_name])

    def test_python_runner_preserves_test_failure_and_discovery_errors(self):
        failing_module = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    def test_fails(self):\n"
            "        self.fail('expected failure')\n"
        )
        failure_code, failure_summary = self._run_modules((failing_module,))
        self.assertEqual(failure_code, 1)
        self.assertEqual(failure_summary["failures"], 1)

        missing_module = f"missing_python_regression_fixture_{id(self):x}"
        error_code, error_summary = self._run_modules((missing_module,))
        self.assertEqual(error_code, 1)
        self.assertGreaterEqual(error_summary["errors"], 1)

    def test_local_preflight_executes_and_retains_all_python_regression_modules(self):
        runner = object.__new__(verification.VerificationRunner)
        module_line = "Modules: " + ", ".join(verification.PYTHON_REGRESSION_TEST_MODULES)
        result = SimpleNamespace(returncode=0, stdout=f"{module_line}\nRan tests\n", stderr="")

        with patch.object(verification.subprocess, "run", return_value=result) as run:
            runner._verify_python_regression_tests(self.log)

        args = run.call_args.args[0]
        self.assertEqual(args, [sys.executable, "-m", "Scripts.run_python_regression_tests"])
        self.assertEqual(run.call_args.kwargs["cwd"], verification.REPOSITORY_ROOT)
        self.assertEqual(run.call_args.kwargs["env"]["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(run.call_args.kwargs["timeout"], 900)
        self.assertIn(module_line, self.log.read_text(encoding="utf-8"))
        self.assertIn("Ran tests", self.log.read_text(encoding="utf-8"))

    def test_local_preflight_fails_when_a_python_regression_module_fails(self):
        runner = object.__new__(verification.VerificationRunner)
        result = SimpleNamespace(returncode=1, stdout="failure details", stderr="")

        with patch.object(verification.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(verification.GateFailure, "exited with status 1"):
                runner._verify_python_regression_tests(self.log)

        self.assertIn("failure details", self.log.read_text(encoding="utf-8"))

    def test_hosted_preflight_fails_closed_without_successful_python_step(self):
        runner = object.__new__(verification.VerificationRunner)
        runner._workflow_identity = lambda: {"runId": "123", "runAttempt": "1"}
        runner._workflow_identity_is_complete = lambda _identity: True

        with patch.dict(os.environ, {"PIKADEX_PYTHON_TEST_STEP_OUTCOME": "failure"}), patch.object(
            verification.subprocess, "run"
        ) as run:
            with self.assertRaisesRegex(verification.GateFailure, "did not report success"):
                runner._verify_python_regression_tests(self.log)

        run.assert_not_called()
        self.assertIn("failure", self.log.read_text(encoding="utf-8"))

    def test_hosted_preflight_accepts_only_the_recorded_python_test_success(self):
        runner = object.__new__(verification.VerificationRunner)
        runner._workflow_identity = lambda: {"runId": "123", "runAttempt": "1"}
        runner._workflow_identity_is_complete = lambda _identity: True

        with patch.dict(os.environ, {"PIKADEX_PYTHON_TEST_STEP_OUTCOME": "success"}), patch.object(
            verification.subprocess, "run"
        ) as run:
            runner._verify_python_regression_tests(self.log)

        run.assert_not_called()
        self.assertIn("success", self.log.read_text(encoding="utf-8"))

    def test_ci_runs_shared_python_regression_runner_in_existing_step(self):
        workflow_path = Path(verification.__file__).resolve().parents[1] / ".github/workflows/ci.yml"
        workflow = workflow_path.read_text(encoding="utf-8")
        step_start = workflow.index("id: python_tests")
        step_start = workflow.rfind("      - name: Run release verifier Python tests", 0, step_start)
        block_end = workflow.index("\n      - name:", step_start + 1)
        step = workflow[step_start:block_end]

        self.assertIn("id: python_tests", step)
        self.assertIn("run: python3 -m Scripts.run_python_regression_tests", step)
        self.assertIn(
            "PIKADEX_PYTHON_TEST_STEP_OUTCOME: ${{ steps.python_tests.outcome }}",
            workflow,
        )


if __name__ == "__main__":
    unittest.main()
