import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from check_fake_values import FAKE_BODY, PrefixListError, check, load_prefixes, main

# Bad values are assembled here so secret scanners don't flag this file.
REAL_BODY = "Qz7" + "aB3xK9mP2" * 7
BEGIN = "-----BEGIN PRIVATE " + "KEY-----"
END = "-----END PRIVATE " + "KEY-----"
JWT_HEAD = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0."

# The shape of the published list, with a few of its prefixes.
PREFIX_LIST = {
    "idLength": 10,
    "delimiter": "-",
    "prefixes": [
        {"prefix": "t", "legacyPrefixes": []},
        {"prefix": "td", "legacyPrefixes": []},
        {"prefix": "sa", "legacyPrefixes": []},
        {"prefix": "sak", "legacyPrefixes": []},
        {"prefix": "c", "legacyPrefixes": []},
        {"prefix": "tddcnfv", "legacyPrefixes": []},
        {"prefix": "rg", "legacyPrefixes": ["rra"]},
    ],
}


class CheckFakeValues(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        lists = tempfile.TemporaryDirectory()
        self.addCleanup(lists.cleanup)
        self.prefix_file = Path(lists.name) / "id-prefixes.json"
        self.prefix_file.write_text(json.dumps(PREFIX_LIST), encoding="utf-8")
        self.ids = load_prefixes(str(self.prefix_file))

    def findings(self, text, name="demo/README.md"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return check(self.root, self.ids)

    def assertFails(self, text):
        self.assertEqual(len(self.findings(text)), 1, text)

    def assertPasses(self, text):
        self.assertEqual(self.findings(text), [], text)

    def test_real_looking_ids_fail(self):
        for value in (
            "td-7k2mq9xw4c",
            "sak-mnopqrstuv",  # No digits.
            "c-9f3kq2m7xz",
            "tddcnfv-9f3kq2m7xz",  # Longest prefix.
            "rra-9f3kq2m7xz",  # Older prefix.
            "td-xxxxxxxxxx",  # Only "fake" marks an ID as fake.
            "c-1111111111",
            "t-0123456789",
        ):
            with self.subTest(value):
                self.assertFails(f"ID: {value}\n")

    def test_id_inside_a_larger_string_fails(self):
        self.assertFails("https://td-7k2mq9xw4c.agent.example.com:443")
        self.assertFails('"arn:role/td-7k2mq9xw4c-server"')

    def test_fake_ids_pass(self):
        for value in ("td-fake68f3nt", "rg-fakeabcdef", "tddcnfv-fake123456"):
            with self.subTest(value):
                self.assertPasses(f"ID: {value}\n")

    def test_unknown_prefix_or_wrong_length_passes(self):
        for value in ("zz-9f3kq2m7xz", "td-9f3kq2m7x", "td-9f3kq2m7xzq"):
            with self.subTest(value):
                self.assertPasses(f"ID: {value}\n")

    def test_ksuid_ids(self):
        self.assertFails("kid: ks_2aB3xK9mP2aB3xK9mP2aB3xK9mP")
        self.assertPasses("kid: ks_FAKEZKAZ9FujwUYPBFmz3r8w43Z")

    def test_ordinary_text_passes(self):
        self.assertPasses(
            "on-behalf td-server td-servers key-management ssh-ed25519 us-central1 "
            "bucket-trust-123456789012-us-west-2 On-premises\n"
        )

    def test_uuids(self):
        self.assertFails("0b9c1d2e-3f4a-4b5c-8d6e-7f8091a2b3c4")
        self.assertFails("0B9C1D2E-3F4A-4B5C-8D6E-7F8091A2B3C4")
        self.assertPasses("fa4e1d2e-3f4a-4b5c-8d6e-7f8091a2b3c4")
        self.assertPasses("00000000-0000-0000-0000-000000000000")

    def test_pem_block_with_key_material_fails(self):
        self.assertFails(f"{BEGIN}\n{REAL_BODY}\n{END}\n")
        self.assertFails(f"    {BEGIN}\n    {REAL_BODY}\n    {END}\n")

    def test_pem_block_on_one_json_line_fails(self):
        self.assertFails(f'"key": "{BEGIN}\\n{REAL_BODY}\\n{END}\\n"')

    def test_fake_and_placeholder_pem_blocks_pass(self):
        for body in (FAKE_BODY + "=", "x" * 64, "...", "your private key here"):
            with self.subTest(body):
                self.assertPasses(f"{BEGIN}\n{body}\n{END}\n")

    def test_truncated_pem_block_ends_at_the_code_fence(self):
        self.assertPasses(f"```\n{BEGIN}\n...\n```\n{'abcD1' * 10}\n")

    def test_key_without_pem_header_fails_once(self):
        key = "MC4CAQAwBQYDK2Vw" + "BCIEIAb3xK9mP2" * 3
        self.assertFails(f"key: {key}\n")
        self.assertFails(f"{BEGIN}\n{key}\n{END}\n")

    def test_jwt_signature(self):
        self.assertFails(JWT_HEAD + "aB3xK9mP2" * 5)
        self.assertPasses(JWT_HEAD + FAKE_BODY)

    def test_findings_name_the_line_and_mask_the_value(self):
        (finding,) = self.findings("one\ntwo td-7k2mq9xw4c\n")
        self.assertTrue(finding.startswith("demo/README.md:2: "))
        self.assertNotIn("td-7k2mq9xw4c", finding)

    def test_short_ids_are_masked(self):
        (finding,) = self.findings("--config-id c-abc123wxyz\n")  # The shortest prefix.
        self.assertNotIn("c-abc", finding)

    def test_every_text_file_is_scanned(self):
        self.assertEqual(len(self.findings("td-7k2mq9xw4c", "a/main.tf")), 1)
        self.assertEqual(len(self.findings("td-7k2mq9xw4c", "b/Tiltfile")), 2)

    def test_skipped_files(self):
        (self.root / ".gitignore").write_text("ignored/\n")
        for name in ("ignored/a.md", "demo/go.sum", ".github/scripts/test_x.py"):
            with self.subTest(name):
                self.assertEqual(self.findings("td-7k2mq9xw4c", name), [])
        (self.root / "image.png").write_bytes(b"\x89PNG\xff\xfe td-7k2mq9xw4c")
        self.assertEqual(check(self.root, self.ids), [])

    def test_main_exit_codes(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            args = ["--root", str(self.root), "--prefixes", str(self.prefix_file)]
            self.assertEqual(main(args), 0)
            self.findings("td-7k2mq9xw4c")
            self.assertEqual(main(args), 1)

    def test_a_missing_or_invalid_prefix_list_fails_closed(self):
        bad = self.prefix_file.with_name("bad.json")
        incomplete = {**PREFIX_LIST, "prefixes": [{"prefix": "zz", "legacyPrefixes": []}]}
        not_letters = {
            **PREFIX_LIST,
            "prefixes": [*PREFIX_LIST["prefixes"], {"prefix": "T.", "legacyPrefixes": []}],
        }
        for text in ("", "{}", "[]", json.dumps(incomplete), json.dumps(not_letters)):
            with self.subTest(text):
                bad.write_text(text, encoding="utf-8")
                with self.assertRaises(PrefixListError):
                    load_prefixes(str(bad))
        with self.assertRaises(PrefixListError):
            load_prefixes(str(bad.with_name("missing.json")))
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--root", str(self.root), "--prefixes", str(bad)]), 2)


if __name__ == "__main__":
    unittest.main()
