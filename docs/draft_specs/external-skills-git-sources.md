# External Skills: Git Sources

## Status and Scope

Draft; not implemented.
This proposal adds `url:` sources to [External Skills](../specs/external-skills.md), which specifies the configuration file, including the `url:`, `ref`, and `subdir` keys, and every rule this step reuses.
Until it is built, the installer rejects a `url:` entry as an error.

## Git Sources

`url:` sources add:

- A clone into `.cache/external-skills/<name>`, which `.gitignore` already excludes, updated with a fast-forward fetch on each install.
- `ref` checkout, and `subdir` as the skills folder inside the clone.
- A failed clone or update is a warning; the previous clone, if any, stays in use.

`--dry-run` never clones or fetches.
