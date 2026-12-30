# Defakto Examples

This repository houses various Defakto deployment and integration examples. All examples are self contained, and come with instructions on how to use them.

## Example values

Examples get copied, so don't put IDs, keys or tokens from a real environment in them. Use values that are clearly fake:

| Value | Use |
|---|---|
| Defakto IDs (`td-`, `c-`, `sa-`, and so on) | The prefix, then `fake` and 6 characters: `td-fakejz6kgf` |
| Key set IDs (`ks_`) | `ks_FAKE` and 23 characters: `ks_FAKEZKAZ9FujwUYPBFmz3r8w43Z` |
| UUIDs | Start with `fa4e`: `fa4e9c94-efd8-4ab8-805a-e874a630e23a` |
| Private and public keys, and JWT signatures | `dGhpcyBpcyBhIGZha2Uga2V5LCB3aGF0IHdvdWxkIHlvdSBleHBlY3Q=` as the whole body, without the `=` in a JWT |
| Cloud account numbers | `123456789012` |
| Domains and email addresses | `example.com`, `user@example.com` |

If people need their own value to run an example, ask for it instead of setting a default.

CI checks IDs, UUIDs, keys and JWT signatures on every pull request. To run the check yourself:

```bash
python3 .github/scripts/check_fake_values.py
```

Only `fake` marks a Defakto ID as fake. A repeated character or all digits after the prefix fails the check. To recognize IDs, the check downloads [the list of Defakto ID prefixes](https://defakto-security.github.io/build-actions/id-prefixes.json), so it needs network access, and it fails if it can't get the list. To use a local copy, add `--prefixes <file>`.

If it flags something that isn't an ID, add that value to `ALLOWED` in the script, with a comment that says what it is. The check doesn't read images, or look for account numbers, hostnames or names, so check those yourself.
