#!/usr/bin/env python3
"""Check that IDs, keys and tokens in the examples are recognizable fakes.

Examples get copied, so they must not hold values from a real environment. A real ID
can't be told apart from an invented one, so every ID must be a recognizable fake.
Reads every text file that Git tracks or would add, and reports:

1. A Defakto ID, such as td-xxxxxxxxxx, whose random part does not start with "fake",
   or a key set or older ID, such as ks_ and 27 characters, that does not start
   with "FAKE". Which text is a Defakto ID comes from the published prefix list.
2. A UUID that does not start with "fa4e".
3. A PEM block that holds key material, or a key printed without its PEM header.
4. A JWT whose signature is not the standard fake.

The prefix list is downloaded from PREFIXES_URL. It holds prefixes only, never IDs.
The check fails if the list can't be fetched or is not valid, because a skipped check
would let real IDs through. Use --prefixes to read a file instead.

Limits: it does not read images or archives, or check hex fingerprints, account
numbers, hostnames, or people's names. Check those yourself.

Findings mask the value, because CI logs are public.

Run from anywhere: python3 .github/scripts/check_fake_values.py
Exits 1 and prints one line per finding, naming the file, line, and fix. Exits 2 if
the prefix list can't be read. Needs network access, Git and the Python standard
library only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# Skipped because they hold hashes, or samples that the check must report.
SKIPPED_NAMES = {"go.sum", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}
SKIPPED_DIRS = (".github/scripts/",)

# base64 of "this is a fake key, what would you expect"
FAKE_BODY = "dGhpcyBpcyBhIGZha2Uga2V5LCB3aGF0IHdvdWxkIHlvdSBleHBlY3Q"

PREFIXES_URL = "https://defakto-security.github.io/build-actions/id-prefixes.json"

# Organization, trust domain and service account. A list without them is not complete.
REQUIRED_PREFIXES = {"t", "td", "sa"}

# Values that have the shape of an ID or UUID but are public or not ours.
# Keep this list short, and say what each entry is.
ALLOWED: set[str] = set()

KSUID = re.compile(r"(?<![A-Za-z0-9])([a-z]{1,7})_([A-Za-z0-9]{27})(?![A-Za-z0-9])")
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


class PrefixListError(Exception):
    """The ID prefix list could not be read or is not valid."""


def parse_prefixes(text: str, source: str) -> tuple[re.Pattern, int]:
    """Return the pattern for a Defakto ID, and the length of its random part."""
    try:
        doc = json.loads(text)
        length, delimiter = doc["idLength"], doc["delimiter"]
        prefixes = {
            p for entry in doc["prefixes"] for p in [entry["prefix"], *entry["legacyPrefixes"]]
        }
        if not (isinstance(length, int) and length > 0 and isinstance(delimiter, str) and delimiter):
            raise ValueError("idLength or delimiter is wrong")
        if not all(isinstance(p, str) and re.fullmatch(r"[a-z]+", p) for p in prefixes):
            raise ValueError("a prefix is not lowercase letters")
        if not REQUIRED_PREFIXES <= prefixes:
            raise ValueError("common prefixes are missing, so the list is not complete")
    except (ValueError, KeyError, TypeError) as error:
        raise PrefixListError(f"{source} is not a valid ID prefix list: {error!r}") from error
    names = "|".join(sorted(prefixes, key=len, reverse=True))
    pattern = re.compile(
        rf"(?<![A-Za-z0-9])({names}){re.escape(delimiter)}([a-z0-9]{{{length}}})(?![A-Za-z0-9])"
    )
    return pattern, length


def load_prefixes(source: str) -> tuple[re.Pattern, int]:
    """Read the prefix list from a URL or a file. Fails closed."""
    if not source.startswith(("http://", "https://")):
        try:
            return parse_prefixes(Path(source).read_text(encoding="utf-8"), source)
        except OSError as error:
            raise PrefixListError(f"Could not read {source}: {error}") from error
    last: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(source, timeout=30) as response:
                return parse_prefixes(response.read().decode("utf-8"), source)
        except PrefixListError:
            raise
        except (OSError, UnicodeDecodeError) as error:
            last = error
            time.sleep(2 * attempt)
    raise PrefixListError(f"Could not fetch {source}: {last}")


def is_repeated(value: str) -> bool:
    return len(set(value)) == 1


def mask(value: str) -> str:
    """Show enough to find the value on its line, and at most a third of it."""
    return value[: min(8, len(value) // 3)] + "…"


def scan_line(line: str, ids: tuple[re.Pattern, int]):
    """Yield (value, problem) for each ID, UUID, bare key or JWT in a line."""
    id_pattern, id_length = ids
    uuids = list(UUID.finditer(line))
    for match in uuids:
        value = match.group().lower()
        if value in ALLOWED or value.startswith("fa4e") or is_repeated(value.replace("-", "")):
            continue
        yield value, 'UUID is not a recognizable fake. Fix: start it with "fa4e"'

    for match in id_pattern.finditer(line):
        value, prefix, random = match.group(), match.group(1), match.group(2)
        if any(u.start() <= match.start() < u.end() for u in uuids):
            continue
        if value not in ALLOWED and not random.startswith("fake"):
            yield value, (
                f'ID is not a recognizable fake. Fix: use "{prefix}-fake" plus '
                f"{id_length - 4} characters, and the same fake everywhere this ID appears"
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


def check(root: Path, ids: tuple[re.Pattern, int]) -> list[str]:
    findings: list[str] = []
    for name in scanned_files(root):
        path = root / name
        if not path.is_file():
            continue  # Deleted but not yet committed, or a submodule.
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue  # Image or archive.
        hits = [
            (n, *hit) for n, line in enumerate(lines, start=1) for hit in scan_line(line, ids)
        ]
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
    parser.add_argument(
        "--prefixes",
        default=PREFIXES_URL,
        help="URL or file of the ID prefix list (default: the published list)",
    )
    args = parser.parse_args(argv)
    try:
        ids = load_prefixes(args.prefixes)
    except PrefixListError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 2
    findings = check(args.root.resolve(), ids)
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
