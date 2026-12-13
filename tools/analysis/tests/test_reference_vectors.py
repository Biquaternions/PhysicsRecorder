"""The references against outputs computed by real Java.

The files in tests/data/ were produced by Java programs that transcribe the server code (kept
outside this repository) and run it on edge cases and 6000 random inputs per formula: Spigot on
Temurin 8 (identical output on Temurin 25 and with -Xint / -Xcomp), Selenium on Temurin 25
(Math.clamp needs Java 21). The files hold every edge case with default parameters, a share of
the edge cases with the non-default parameter sets, the first random cases, and random cases
that tell the two degree-to-radian conversions apart. The complete generated files were also
reproduced without a difference. tests/vectors.py describes the format. Every stored output must
be reproduced exactly: integers equal, doubles bit-equal.
"""

import os
import unittest

from analysis import javamath as jm
from analysis.reference import REFERENCES, HitInputs
from analysis.tests import vectors

FILES = {
    "spigot_1_8_8": "spigot_1_8_8.tsv",
    "selenium_legacy": "selenium_legacy.tsv",
    "selenium_detailed": "selenium_detailed.tsv",
    "selenium_modern": "selenium_modern.tsv",
}


class JavaVectors(unittest.TestCase):
    maxDiff = None

    def _check(self, name: str, minimum: int) -> None:
        path = os.path.join(vectors.DATA_DIR, FILES[name])
        self.assertEqual(vectors.VectorFile(path).formula, name)
        self.assertEqual(vectors.check_header(path), [])
        count, failures = vectors.check_file(path)
        self.assertGreaterEqual(count, minimum)
        self.assertEqual(failures[:10], [], "%d of %d cases differ" % (len(failures), count))

    def test_spigot_1_8_8(self):
        self._check("spigot_1_8_8", 350)

    def test_selenium_legacy(self):
        self._check("selenium_legacy", 450)

    def test_selenium_detailed(self):
        self._check("selenium_detailed", 450)

    def test_selenium_modern(self):
        self._check("selenium_modern", 450)

    def test_every_file_covers_the_edge_cases(self):
        for name, filename in FILES.items():
            tags = {row[0] for row in vectors.VectorFile(os.path.join(vectors.DATA_DIR, filename)).rows}
            for tag in ("yaw", "power", "zero_residual", "clamp", "vertical", "resistance", "degenerate", "random"):
                self.assertIn(tag, tags, name)

    def test_default_parameters_in_the_files_are_the_modules_defaults(self):
        for name, filename in FILES.items():
            stored = vectors.VectorFile(os.path.join(vectors.DATA_DIR, filename)).params[0]
            self.assertEqual(stored, dict(REFERENCES[name].DEFAULTS), name)

    def test_sine_tables_match_the_jvm_tables(self):
        # The digests are in the headers of the vector files (Temurin 8 and 25 agree on both).
        self.assertEqual(
            vectors.table_digest(jm.legacy_sin_table()),
            "87a67a39fff59636acb04edcda4ef622831037291f11fb61586c57596771dac2",
        )
        self.assertEqual(
            vectors.table_digest(jm.modern_sin_table()),
            "658bae2969c36e4b7dcc454ccb4391ae218285ce97517839603720e4385b6195",
        )


class Registry(unittest.TestCase):
    def test_modules(self):
        self.assertEqual(list(REFERENCES), ["spigot_1_8_8", "selenium_legacy", "selenium_detailed", "selenium_modern"])
        hit = HitInputs(0.0, 64.0, 0.0, 0.0, True, 1, 0.0, 64.0, 3.0, 0.0, -0.0784000015258789, 0.0, True)
        for name, module in REFERENCES.items():
            self.assertEqual(module.NAME, name)
            self.assertTrue(module.SOURCE)
            out = module.apply(hit)
            self.assertEqual(out, module.apply(hit, dict(module.DEFAULTS)))
            self.assertEqual(len(out.s12), 3)

    def test_unknown_or_missing_parameters_are_rejected(self):
        hit = HitInputs(0.0, 64.0, 0.0, 0.0, False, 0, 0.0, 64.0, 3.0, 0.0, 0.0, 0.0, True)
        with self.assertRaises(ValueError):
            REFERENCES["spigot_1_8_8"].apply(hit, {"horizontal": 0.4})
        for name in ("selenium_legacy", "selenium_detailed", "selenium_modern"):
            module = REFERENCES[name]
            with self.assertRaises(ValueError):
                module.apply(hit, dict(module.DEFAULTS, frictoin=2.0))
            incomplete = dict(module.DEFAULTS)
            del incomplete["horizontal"]
            with self.assertRaises(ValueError):
                module.apply(hit, incomplete)


if __name__ == "__main__":
    unittest.main()
