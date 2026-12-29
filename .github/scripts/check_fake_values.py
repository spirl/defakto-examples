#!/usr/bin/env python3
"""Check that IDs, keys and tokens in the examples are recognizable fakes.

Examples get copied, so they must not hold values from a real environment. A real ID
can't be told apart from an invented one, so anything ID-shaped must be a recognizable
fake. Reads every text file that Git tracks or would add, and reports:

1. A Defakto ID, such as td-xxxxxxxxxx, whose random part does not start with "fake",
   or a key set or older ID, such as ks_ and 27 characters, that does not start
   with "FAKE".
2. A UUID that does not start with "fa4e".
3. A PEM block that holds key material, or a key printed without its PEM header.
4. A JWT whose signature is not the standard fake.

One repeated character (c-1111111111) or all digits (t-0123456789) also pass:
a real ID is almost never either one.

An ID with no digits is reported only after a prefix in LETTER_ID_PREFIXES, because
ordinary text such as on-behalf has the same shape.

Limits: it does not read images or archives, or check hex fingerprints, account
numbers, hostnames, or people's names. Check those yourself.

Findings mask the value, because CI logs are public.

Run from anywhere: python3 .github/scripts/check_fake_values.py
Exits 1 and prints one line per finding, naming the file, line, and fix.
Needs Git and the Python standard library only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# Skipped because they hold hashes, or samples that the check must report.
SKIPPED_NAMES = {"go.sum", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}
SKIPPED_DIRS = (".github/scripts/",)

# base64 of "this is a fake key, what would you expect"
FAKE_BODY = "dGhpcyBpcyBhIGZha2Uga2V5LCB3aGF0IHdvdWxkIHlvdSBleHBlY3Q"

# Values that have the shape of an ID or UUID but are public or not ours.
# Keep this list short, and say what each entry is.
ALLOWED = {
    "darwin-aarch64",  # platform name in the Maven wrapper
    "ssh-ed25519",  # SSH key type
}

# Prefixes of the IDs that appear in CLI output and configuration.
LETTER_ID_PREFIXES = "t|td|tdd|tdk|c|cv|sa|sak|rlm|rg|rra|owi|sawif|aatt|fl|u|ui|sc|sck"

ID = re.compile(r"(?<![A-Za-z0-9])([a-z]{1,7})-([a-z0-9]{6,12})(?![A-Za-z0-9])")
LETTER_ID = re.compile(
    rf"(?<![A-Za-z0-9-])(?:{LETTER_ID_PREFIXES})-(?!fake)[a-z]{{10}}(?![A-Za-z0-9])"
)
KSUID = re.compile(r"(?<![A-Za-z0-9])([a-z]{1,7})_([A-Za-z0-9]{27})(?![A-Za-z0-9])")
CLOUD_REGION = re.compile(r"[a-z]+-(?:north|south|east|west|central)+\d")
UUID = re.compile(
    r"(?<![A-Za-z0-9])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![A-Za-z0-9])", re.I
)
PEM_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]+-----")
PEM_END = re.compile(r"-----END [A-Z0-9 ]+-----")
BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{40,}")
# How the base64 starts for Ed25519 and P-256 keys, private then public, and for
# a PEM file that was itself base64-encoded.
HEADERLESS_KEY = re.compile(
    r"(?:MC4CAQAwBQYDK2Vw|MIGHAgEAMBMGByqGSM49|MCowBQYDK2Vw|MFkwEwYHKoZIzj0C|LS0tLS1CRUdJTi)"
    r"[A-Za-z0-9+/]{20,}"
)
JWT = re.compile(r"eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.([\w-]{20,})")


def is_repeated(value: str) -> bool:
    return len(set(value)) == 1


def mask(value: str) -> str:
    """Show enough to find the value on its line, and at most a third of it."""
    return value[: min(8, len(value) // 3)] + "…"


def scan_line(line: str):
    """Yield (value, problem) for each ID, UUID, bare key or JWT in a line."""
    uuids = list(UUID.finditer(line))
    for match in uuids:
        value = match.group().lower()
        if value in ALLOWED or value.startswith("fa4e") or is_repeated(value.replace("-", "")):
            continue
        yield value, 'UUID is not a recognizable fake. Fix: start it with "fa4e"'

    for match in ID.finditer(line):
        value, prefix, random = match.group(), match.group(1), match.group(2)
        if any(u.start() <= match.start() < u.end() for u in uuids):
            continue
        if value in ALLOWED or CLOUD_REGION.fullmatch(value):
            continue
        if random.startswith("fake") or is_repeated(random) or random.isdigit():
            continue
        if any(c.isdigit() for c in random):
            yield value, (
                f'ID is not a recognizable fake. Fix: use "{prefix}-fake" plus 6 '
                f"characters, and the same fake everywhere this ID appears"
            )

    for match in LETTER_ID.finditer(line):
        value = match.group()
        prefix, random = value.split("-")
        if value not in ALLOWED and not is_repeated(random):
            yield value, (
                f'ID is not a recognizable fake. Fix: use "{prefix}-fake" plus 6 '
                f"characters, and the same fake everywhere this ID appears"
            )

    for match in KSUID.finditer(line):
        prefix, random = match.groups()
        if not random.upper().startswith("FAKE") and not is_repeated(random):
            yield match.group(), (
                f'ID is not a recognizable fake. Fix: use "{prefix}_FAKE" plus 23 '
                f"characters, and the same fake everywhere this ID appears"
            )

    for match in HEADERLESS_KEY.finditer(line):
        yield match.group(), f"key material. Fix: replace it with {FAKE_BODY}="

    for match in JWT.finditer(line):
        if match.group(1) != FAKE_BODY:
            yield match.group(), (
                f"JWT signature is not the standard fake. Fix: re-encode the token with "
                f"fake claims and use {FAKE_BODY} as the signature"
            )


def scan_pem(lines: list[str]):
    """Yield (line_number, value, problem) for each PEM block with key material."""
    inside = False
    for number, line in enumerate(lines, start=1):
        # JSON examples hold a whole PEM block on one line, with \n escapes.
        for part in line.replace("\\n", "\n").split("\n"):
            if PEM_BEGIN.search(part):
                inside = True
                part = PEM_BEGIN.split(part)[-1]
            if inside:
                for run in BASE64_RUN.findall(PEM_END.split(part)[0]):
                    if run != FAKE_BODY and not is_repeated(run):
                        yield number, run, (
                            "PEM block holds what looks like a real key or certificate. "
                            f"Fix: replace the body with {FAKE_BODY}="
                        )
            # A closing code fence ends a block that was cut short.
            if PEM_END.search(part) or part.strip().startswith("```"):
                inside = False


def scanned_files(root: Path) -> list[str]:
    """List the files Git tracks, plus new ones it does not ignore."""
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    return sorted(
        name
        for name in set(listed.split("\0"))
        if name
        and not name.startswith(SKIPPED_DIRS)
        and name.rsplit("/", 1)[-1] not in SKIPPED_NAMES
    )


def check(root: Path) -> list[str]:
    findings: list[str] = []
    for name in scanned_files(root):
        path = root / name
        if not path.is_file():
            continue  # Deleted but not yet committed, or a submodule.
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue  # Image or archive.
        hits = [(n, *hit) for n, line in enumerate(lines, start=1) for hit in scan_line(line)]
        # A key inside a PEM block may already be reported as a bare key.
        seen = {(number, mask(value)) for number, value, _ in hits}
        hits += [hit for hit in scan_pem(lines) if (hit[0], mask(hit[1])) not in seen]
        findings += [
            f"{name}:{number}: {mask(value)} {problem}."
            for number, value, problem in sorted(hits)
        ]
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="repository root (default: this script's repository)",
    )
    args = parser.parse_args(argv)
    findings = check(args.root.resolve())
    for finding in findings:
        print(finding)
    if findings:
        print(
            f"\n{len(findings)} value(s) that are not recognizable fakes. "
            f'See README.md, "Example values".',
            file=sys.stderr,
        )
        return 1
    print("Fake value check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
