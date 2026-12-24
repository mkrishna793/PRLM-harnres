import json
import unittest

from smater_rplm.context import ContextBuilder, ContextOverflow


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.frame = {"goal": "P-17", "scenario": "backup"}
        self.rule = {"key": "pressure", "value": "35 kPa", "source": "µ.pdf"}

    def pack(self, counter=None, **changes):
        params = dict(frame=self.frame, required=[self.rule], optional=[], limit=512, reserve=17)
        return ContextBuilder(counter).build(**(params | changes))

    def test_exact_fit_preserves_utf8_and_reserve(self):
        expected = json.dumps(
            dict(frame=self.frame, evidence=[self.rule]),
            sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        )
        size = len(expected.encode())
        self.assertEqual(self.pack(limit=size + 17), dict(
            text=expected, used=size, remaining=0, omitted=[],
        ))
        with self.assertRaises(ContextOverflow) as err:
            self.pack(limit=size + 16)
        self.assertEqual((err.exception.needed, err.exception.limit), (size + 17, size + 16))

    def test_frame_must_fit_even_without_evidence(self):
        with self.assertRaises(ContextOverflow):
            self.pack(required=[], limit=20, reserve=20)

    def test_optional_priority_ties_and_oversized_candidates(self):
        choices = [
            {"key": "x", "priority": 2, "data": "a" * 5000},
            {"key": "b", "priority": 1},
            {"key": "a", "priority": 1},
            {"key": "c", "priority": 4},
        ]
        exact = self.pack(optional=choices[2:])["used"] + 17
        result = self.pack(optional=choices, limit=exact)
        self.assertEqual(json.loads(result["text"])["evidence"], [self.rule, choices[3], choices[2]])
        self.assertEqual(result["omitted"], ["x", "b"])
        self.assertEqual(self.pack(optional=choices[::-1], limit=exact), result)

    def test_duplicates_and_stable_order(self):
        other = {"key": "duty", "value": {"shaft": 8}}
        baseline = self.pack(required=[other, self.rule])
        self.assertEqual(self.pack(required=[self.rule, other, other], optional=[other]), baseline)
        with self.assertRaises(ValueError):
            self.pack(optional=[dict(self.rule, value="29 psi")])

    def test_injected_counter_receives_complete_packets(self):
        def count(text):
            return 10 + len(json.loads(text)["evidence"]) ** 2

        result = self.pack(count, optional=[{"key": "x"}, {"key": "y"}], limit=31)
        self.assertEqual(result["used"], count(result["text"]))
        self.assertEqual(result["omitted"], ["y"])
        self.assertEqual(result["remaining"], 0)

    def test_first_optional_boundary_without_required(self):
        single = self.pack(required=[], optional=[self.rule])
        self.assertEqual(single, self.pack())
        partial = self.pack(required=[], optional=[self.rule], limit=single["used"] + 16)
        self.assertEqual(partial["omitted"], ["pressure"])
        self.assertEqual(json.loads(partial["text"])["evidence"], [])

    def test_reject_invalid_parameters(self):
        for invalid in [
            {"limit": -1}, {"limit": True}, {"limit": 2.5}, {"reserve": -1},
            {"reserve": 513}, {"reserve": False}, {"frame": []}, {"required": [{}]},
            {"optional": [{"key": " "}]}, {"optional": [{"key": "a", "priority": "bad"}]},
            {"frame": {"value": float("nan")}}, {"counter": lambda _: -1},
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.pack(**invalid)
