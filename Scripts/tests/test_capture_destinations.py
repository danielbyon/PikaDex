import base64
from contextlib import closing
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from Scripts.DataPipeline.MoveReferenceBaseline import audit_destinations as audit


def key(family, *parts):
    return family + ":" + ".".join(base64.b64encode(p.encode()).decode() for p in parts)


def record(family, identity, attrs=None, **edges):
    return family, {
        "key": identity,
        "attributes": [{"name": k, "value": v} for k, v in (attrs or {}).items()],
        "relationships": [{"name": k, "targetKeys": v} for k, v in edges.items()],
    }


def run_audit(rows):
    with closing(sqlite3.connect(":memory:")) as db:
        return audit.audit_rows(lambda: iter(rows), db)


def targets(row, field):
    return next(edge["targetKeys"] for edge in row[1]["relationships"] if edge["name"] == field)


class CaptureDestinationTests(unittest.TestCase):
    def setUp(self):
        national = {"z_game": "string:national"}
        red = {"z_game": "string:red"}
        self.move = key("StoredMove", "string:national", "number:58", "string:Ice Beam")
        red_move = key("StoredMove", "string:red", "number:58", "string:Ice Beam")
        red_tm = key("StoredMachine", "string:red", "number:0", "number:1")
        self.form = key(audit.FORM, "string:national", "number:122", "number:0", "string:Mr. Mime")

        def entry(method, machines):
            identity = key(audit.ENTRY, "string:national", "string:" + method, "number:0",
                           self.form, self.move, ",".join(machines), "")
            return record(audit.ENTRY, identity, dict(national, z_learnsetType="string:" + method),
                          z_fathers=[], z_form=[self.form], z_move=[self.move], z_machine=machines)

        self.tm = record("StoredMachine", red_tm, red, z_move=[red_move])
        self.machine_entry = entry("Machine", [red_tm])
        self.breeding = entry("Breeding", [])
        self.owner = record(audit.FORM, self.form, dict(national, z_familyName="string:Mime", z_name="string:Mr. Mime"),
                            z_evolutions=[],
                            z_learnsetEntries=[self.breeding[1]["key"], self.machine_entry[1]["key"]])
        self.evolution = record(audit.EVOLUTION, key(audit.EVOLUTION, "example"), {
            **national, "z_familyName": "string:Mime", "z_methodName": "string:trade", "z_conditionName": "null", "z_conditionName2": "null",
        }, z_from=[self.form], z_to=[self.form], item=[], move=[], ability=[], pokemon=[])
        targets(self.owner, "z_evolutions").append(self.evolution[1]["key"])
        self.rows = [self.owner, self.machine_entry, self.breeding, self.tm, self.evolution,
                     record("StoredMove", red_move, red), record("StoredMove", self.move, national)]

    def test_national_machine_and_empty_optional_sets_resolve_out_of_order(self):
        result = run_audit(self.rows)
        self.assertEqual(result["nationalCrossGameMachineLinks"], 1)
        self.assertEqual(result["nationalBreedingEntriesWithoutFathers"], 1)
        self.assertEqual(result["evolutionsWithoutMembership"], 0)
        fields = result["relationships"]
        self.assertEqual(len(fields), 13)
        self.assertEqual(fields["StoredLearnsetEntry.z_fathers"], {"owners": 2, "targets": 0, "emptyOwners": 2})
        self.assertEqual(fields["StoredPokemonForm.z_learnsetEntries"]["targets"], 2)
        self.assertEqual(fields["StoredEvolution.item"]["emptyOwners"], 1)
        targets(self.owner, "z_evolutions").clear()
        next(a for a in self.evolution[1]["attributes"] if a["name"] == "z_familyName")["value"] = "string:Unowned"
        self.assertEqual(run_audit(self.rows)["evolutionsWithoutMembership"], 1)

    def test_red_tm1_with_well_formed_missing_move_fails(self):
        absent = key("StoredMove", "string:red", "number:404", "string:Absent")
        targets(self.tm, "z_move")[:] = [absent]
        with self.assertRaisesRegex(ValueError, "z_move: missing destination") as caught:
            run_audit([self.tm])
        self.assertIn(absent, str(caught.exception))

    def test_wrong_destination_family_fails_even_if_key_exists(self):
        for row, field in [(self.tm, "z_move"), (self.breeding, "z_fathers"), (self.owner, "z_evolutions"),
                           (self.owner, "z_learnsetEntries"), (self.evolution, "z_from")]:
            with self.subTest(field=field):
                linked = targets(row, field)
                saved = linked[:]
                linked[:] = [self.tm[1]["key"]]
                with self.assertRaisesRegex(ValueError, field + ": expected Stored"):
                    run_audit(self.rows)
                linked[:] = saved

    def test_required_to_one_and_method_specific_cardinality(self):
        for row, field, replacement in [
            (self.tm, "z_move", []), (self.tm, "z_move", [self.move, self.move]),
            (self.machine_entry, "z_form", []), (self.machine_entry, "z_move", []),
            (self.machine_entry, "z_machine", []), (self.breeding, "z_machine", [self.tm[1]["key"]]),
            (self.evolution, "z_to", []),
        ]:
            with self.subTest(field=field, size=len(replacement)):
                linked = targets(row, field)
                saved = linked[:]
                linked[:] = replacement
                with self.assertRaisesRegex(ValueError, field + ": .*"):
                    run_audit(self.rows)
                linked[:] = saved

    def test_evolution_method_and_both_condition_slots_require_their_destinations(self):
        tags = self.evolution[1]["attributes"]
        for tag, value, field in [("z_methodName", "levelUpKnowingMove", "move"),
                                  ("z_methodName", "tradeForPokemon", "pokemon"),
                                  ("z_methodName", "useItem", "item"),
                                  ("z_conditionName", "haveAbility", "ability"),
                                  ("z_conditionName2", "haveAbility", "ability")]:
            with self.subTest(tag=tag, field=field):
                attr = next(a for a in tags if a["name"] == tag)
                previous = attr["value"]
                attr["value"] = "string:" + value
                with self.assertRaisesRegex(ValueError, field + ": invalid cardinality"):
                    run_audit(self.rows)
                attr["value"] = previous

    def test_membership_requires_unique_existing_target_and_correct_inverse(self):
        members = targets(self.owner, "z_learnsetEntries")
        entry = members.pop()
        with self.assertRaisesRegex(ValueError, "absent from its owner"):
            run_audit(self.rows)
        other = record(audit.FORM, key(audit.FORM, "other"),
                       {"z_game": "string:national", "z_name": "string:Other", "z_familyName": "string:Other"},
                       z_evolutions=[], z_learnsetEntries=[entry])
        with self.assertRaisesRegex(ValueError, "belongs to"):
            run_audit(self.rows + [other])
        members.extend([entry, entry])
        with self.assertRaisesRegex(ValueError, "duplicate set member"):
            run_audit(self.rows)
        members.pop()
        targets(self.owner, "z_evolutions").append(key(audit.EVOLUTION, "absent"))
        with self.assertRaisesRegex(ValueError, "z_evolutions: missing destination"):
            run_audit(self.rows)

    def test_evolution_membership_rejects_equal_count_swaps_between_games_or_families(self):
        for game, family in [("red", "Mime"), ("national", "Abra")]:
            with self.subTest(game=game, family=family):
                attrs = {"z_game": "string:" + game, "z_familyName": "string:" + family}
                second = record(audit.FORM, key(audit.FORM, game, family), dict(attrs, z_name="string:Other"),
                                z_evolutions=[], z_learnsetEntries=[])
                rule = record(audit.EVOLUTION, key(audit.EVOLUTION, game, family), {
                    **attrs, "z_methodName": "string:trade", "z_conditionName": "null", "z_conditionName2": "null",
                }, z_from=[second[1]["key"]], z_to=[second[1]["key"]], item=[], move=[], ability=[], pokemon=[])
                targets(second, "z_evolutions").append(rule[1]["key"])
                rows = self.rows + [second, rule]
                self.assertEqual(run_audit(rows)["evolutionsWithoutMembership"], 0)
                first_list, second_list = targets(self.owner, "z_evolutions"), targets(second, "z_evolutions")
                first_list[0], second_list[0] = second_list[0], first_list[0]
                try:
                    with self.assertRaisesRegex(ValueError, "z_evolutions: .*belongs to another game or family"):
                        run_audit(rows)
                finally:
                    first_list[0], second_list[0] = second_list[0], first_list[0]

    def test_family_lists_include_non_endpoints_and_share_one_national_variant(self):
        listed = self.evolution[1]["key"]
        alternate = dict(self.evolution[1], key=key(audit.EVOLUTION, "alternative"))
        sibling = record(audit.FORM, key(audit.FORM, "sibling"), {
            "z_name": "string:Sibling", "z_game": "string:national", "z_familyName": "string:Mime",
        }, z_evolutions=[listed], z_learnsetEntries=[])
        rows = self.rows + [(audit.EVOLUTION, alternate), sibling]
        result = run_audit(rows)
        self.assertEqual(result["evolutionsWithoutMembership"], 1)
        self.assertEqual(result["nonEndpointEvolutionMemberships"], 1)
        targets(sibling, "z_evolutions")[0] = alternate["key"]
        with self.assertRaisesRegex(ValueError, "Inconsistent z_evolutions"):
            run_audit(rows)
        targets(sibling, "z_evolutions").clear()
        with self.assertRaisesRegex(ValueError, "Inconsistent z_evolutions"):
            run_audit(rows)

    def test_non_national_family_keeps_both_rules_for_one_endpoint_pair(self):
        attrs = {"z_game": "string:red", "z_familyName": "string:Mime"}
        form = record(audit.FORM, key(audit.FORM, "red", "Mime"), dict(attrs, z_name="string:Mime"),
                      z_evolutions=[], z_learnsetEntries=[])
        rules = []
        for method in ("trade", "friendship"):
            rule = record(audit.EVOLUTION, key(audit.EVOLUTION, "red", method), {
                **attrs, "z_methodName": "string:" + method, "z_conditionName": "null", "z_conditionName2": "null",
            }, z_from=[form[1]["key"]], z_to=[form[1]["key"]], move=[], pokemon=[], ability=[], item=[])
            rules.append(rule)
            targets(form, "z_evolutions").append(rule[1]["key"])
        self.assertEqual(run_audit([form, *rules])["evolutionsWithoutMembership"], 0)
        targets(form, "z_evolutions").pop()
        with self.assertRaisesRegex(ValueError, "Inconsistent z_evolutions"):
            run_audit([form, *rules])

    def test_missing_empty_field_duplicate_key_and_non_national_cross_game_fail(self):
        self.owner[1]["relationships"].pop(0)
        with self.assertRaisesRegex(ValueError, "inventory differs.*z_evolutions"):
            run_audit(self.rows)
        with self.assertRaisesRegex(ValueError, "Duplicate captured destination"):
            run_audit([self.tm, self.tm])
        self.owner[1]["relationships"].append({"name": "z_evolutions", "targetKeys": []})
        self.machine_entry[1]["attributes"][0]["value"] = "string:blue"
        with self.assertRaisesRegex(ValueError, "unexpected cross-game machine"):
            run_audit(self.rows)

    def test_capture_stream_handles_records_across_read_boundaries_and_checks_counts(self):
        row = dict(self.tm[1], attributes=[{"name": "example", "value": "é" * 70000}])
        snapshot = {"datasets": ["red"], "entities": [{"name": "StoredMachine", "records": [row]}],
                    "modelFingerprint": "example", "schemaVersion": 2}
        stream = io.StringIO(json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False))
        self.assertEqual(list(audit.captured_rows(stream, {"StoredMachine": 1})), [("StoredMachine", row)])
        with self.assertRaisesRegex(ValueError, "Expected"):
            list(audit.captured_rows(stream, {"StoredMachine": 0}))

    def test_substituted_snapshot_fails_authentication_before_indexing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = audit.FROZEN.with_name("PokemonReferenceBaseline") / "manifest.json"
            (root / "manifest.json").write_bytes(manifest.read_bytes())
            (root / "canonical-snapshot.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "snapshot digest mismatch"):
                audit.audit_capture(root, root)
            self.assertEqual(len(list(root.iterdir())), 2)

    def test_replaced_audit_source_prevents_receipt_publication(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "audit_destinations.py"
            source.write_bytes(Path(audit.__file__).read_bytes())
            spec = importlib.util.spec_from_file_location("private_audit", source)
            private_audit = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(private_audit)

            def replace_source(capture, scratch):
                replacement = root / "replacement.py"
                replacement.write_text("# edited during the audit\n", encoding="utf-8")
                replacement.replace(source)
                return {"status": "PASS"}

            receipt = root / "receipt.json"
            argv = [str(source), "--capture", temp, "--scratch", temp, "--receipt", str(receipt)]
            with patch("sys.argv", argv), patch.object(private_audit, "audit_capture", replace_source):
                with self.assertRaisesRegex(ValueError, "Audit source changed"):
                    private_audit.main()
            self.assertFalse(receipt.exists())
