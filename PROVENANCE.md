# WealthLens origin and source evidence

Original project: [@top050111-ship-it/WealthLens](https://github.com/top050111-ship-it/WealthLens). The public attribution marker is **`WL-ORIGIN-TOP050111-20261222-7F3B9C`**. It appears in the visible credit and selected source files, but can be removed from a copy.

## Dated baseline

- December 22, 2026: [final review merge commit](https://github.com/top050111-ship-it/WealthLens/commit/978ab8bb8a86abc7326be11285e49f776c270cd8) and [review PR #45](https://github.com/top050111-ship-it/WealthLens/pull/45).
- Git tree: `c57a69ddc8f399852ceab3cb0835357c63ea3da9`.
- [Source file manifest](provenance/2026-12-22-final-review.json): SHA-256 of each exact Git blob from that pre-marker commit (including its path, Git blob hash, and size).
- SHA-256 of the manifest itself: `48fd64969d8e1db6dea9c48fc96c5bdfc999dc1038be790ea1809ff474239ce5`.

The GitHub commit, PR timestamps, and manifest give a reproducible record of what was published at that point. Git metadata and hashes alone are not a legal determination of authorship, trusted timestamp notarization, or proof of infringement. Keep the original repository history and a separate copy of this manifest.

## Verify or compare

From a trusted clone of the original repository:

```sh
python scripts/record_provenance.py verify provenance/2026-12-22-final-review.json
```

To record a later milestone (choose a new file; the tool never overwrites earlier records):

```sh
python scripts/record_provenance.py record HEAD provenance/next-milestone.json
```

For a suspected copied public repository, compare its local clone without executing its code:

```sh
python scripts/record_provenance.py --repo /path/to/candidate-clone compare provenance/2026-12-22-final-review.json HEAD
```

The comparison lists exact matching file bytes even if renamed. Shared libraries, standard boilerplate, lawful forks and licensed copies may also match. Modified copies may not match exactly.

## Look for the origin marker

[Search public GitHub code for the marker](https://github.com/search?q=%22WL-ORIGIN-TOP050111-20261222-7F3B9C%22+NOT+repo%3Atop050111-ship-it%2FWealthLens&type=code). GitHub's code search covers indexed default branches; it cannot detect every copy, private repository, or removed marker. Repository traffic is aggregate (not the identity of everyone who cloned it). Review any candidate's license, attribution and differences before deciding whether there is a concern.

Public AGPL code may be copied, modified and redistributed under the license. A match does not imply misuse. Follow [NOTICE.md](NOTICE.md) and [LICENSE](LICENSE). Do not automate infringement allegations, takedown requests, hidden tracking, or unauthorized access.
