"""Tests for configurable pause and recovery conditions."""

import unittest

from sullairlink.collection.ingestion_policy import (
    IngestionPauseGuard,
    IngestionPausePolicy,
)
from sullairlink.storage.database import RegisterObservation


class IngestionPausePolicyTests(unittest.TestCase):
    # These cases pin down the default network-pressure rule and hysteresis.
    def test_invalid_pressure_pauses_and_requires_two_good_samples_to_resume(self):
        guard = IngestionPauseGuard()
        invalid = RegisterObservation(
            register_key="network_pressure",
            raw_words=(0xFFFF,),
            decoded_numeric=4095.9375,
            unit="PSIG",
            status="invalid",
        )
        good = RegisterObservation(
            register_key="network_pressure",
            raw_words=(1600,),
            decoded_numeric=100.0,
            unit="PSIG",
        )

        paused = guard.evaluate(connected=True, observations=[invalid])
        self.assertEqual(paused.transition, "paused")
        self.assertTrue(paused.paused)
        self.assertTrue(guard.evaluate(connected=True, observations=[good]).paused)
        resumed = guard.evaluate(connected=True, observations=[good])
        self.assertEqual(resumed.transition, "resumed")
        self.assertFalse(resumed.paused)

    def test_controller_unreachable_pauses_once_and_valid_pressure_recovers(self):
        policy = IngestionPausePolicy.from_value({
            "conditions": [{
                "register_key": "network_pressure",
                "operator": "above",
                "value": 175,
            }],
            "pause_on_controller_unreachable": True,
            "resume_after_samples": 1,
        })
        guard = IngestionPauseGuard(policy)

        first = guard.evaluate(connected=False, observations=[])
        repeated = guard.evaluate(connected=False, observations=[])
        recovered = guard.evaluate(connected=True, observations=[RegisterObservation(
            register_key="network_pressure", raw_words=(1600,), decoded_numeric=100.0,
            unit="PSIG",
        )])

        self.assertEqual(first.transition, "paused")
        self.assertIsNone(repeated.transition)
        self.assertEqual(recovered.transition, "resumed")

    def test_policy_parsing_keeps_operator_adjustments(self):
        policy = IngestionPausePolicy.from_value({
            "enabled": True,
            "conditions": [{
                "register_key": "network_pressure",
                "operator": "above",
                "value": 160,
            }],
            "combine": "all",
            "pause_after_samples": 3,
            "resume_after_samples": 4,
        })

        self.assertEqual(policy.to_dict()["conditions"][0]["value"], 160.0)
        self.assertEqual(policy.combine, "all")
        self.assertEqual(policy.pause_after_samples, 3)
        self.assertEqual(policy.resume_after_samples, 4)


if __name__ == "__main__":
    unittest.main()
