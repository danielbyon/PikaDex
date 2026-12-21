import unittest

from Scripts import release_verification


class PhaseNoticeTests(unittest.TestCase):
    def test_allowlisted_phase_has_compact_start_and_terminal_notices(self):
        self.assertEqual(
            release_verification.phase_notice("execute_Modules", "start", 0),
            "::notice title=PD phase::phase=execute_Modules event=start elapsed_seconds=0",
        )
        self.assertEqual(
            release_verification.phase_notice("execute_Modules", "terminal", 91, "failed"),
            "::notice title=PD phase::phase=execute_Modules event=terminal "
            "elapsed_seconds=91 outcome=failed",
        )

    def test_unallowlisted_or_malformed_fields_are_suppressed(self):
        for gate, event, elapsed, outcome in (
            ("other_gate", "start", 0, None),
            ("execute_Modules\n::error::injected", "start", 0, None),
            ("execute_Modules", "other", 0, None),
            ("execute_Modules", "terminal", -1, "passed"),
            ("execute_Modules", "terminal", 1_000_000, "passed"),
            ("execute_Modules", "terminal", 1, "private details"),
        ):
            with self.subTest(gate=gate, event=event):
                self.assertIsNone(
                    release_verification.phase_notice(gate, event, elapsed, outcome)
                )


if __name__ == "__main__":
    unittest.main()
