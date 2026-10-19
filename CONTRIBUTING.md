# Working on this repository

These are the rules our group agreed on. Keep to them so the history stays readable.

## 1. Naming conventions

| What | Convention | Example |
|------|-----------|---------|
| Folders | lowercase, hyphen between words | `docs/diagrams` |
| Python modules and packages | lowercase, underscores | `disk_scanner.py` |
| Classes | PascalCase | `FlushDnsFix`, `DiskCollector` |
| Functions and variables | snake_case | `take_snapshot()`, `free_bytes` |
| Fix IDs | `<category>.<action>` | `network.reset_dns`, `process.end_hung` |
| Test files | `test_` + module name | `tests/test_disk_scanner.py` |
| Documents | lowercase, hyphens, **no version or date in the name** | `requirements.pdf`, not `requirements_v2_final.pdf` |
| Branches | `<type>/<short-description>` | `feature/disk-scan`, `fix/dns-undo`, `docs/requirements` |
| Version tags | `vMAJOR.MINOR.PATCH` | `v0.1.0`, `v0.2.0`, `v1.0.0` |

## 2. Commit messages

Format:

```
<type>: <what changed, in present tense>
```

Types we use: `feat` (new feature), `fix` (bug fix), `docs` (documents), `test` (tests), `refactor` (code change with no new behaviour), `chore` (setup, config, tooling).

Good:
- `feat: add free-space check to disk collector`
- `docs: add non-functional requirements NFR-01 to NFR-09`
- `fix: restore original DNS servers when verify fails`

Not acceptable: `update`, `changes`, `final`, `asdf`, `fixed stuff`.

Mention the backlog or requirement ID when it helps, e.g. `feat: dry-run flag for fix command (PB-08)`.

## 3. Branches and pull requests

- `main` always holds working code and the latest documents.
- Do your work on a branch, push it, and open a pull request into `main`.
- At least one other member reviews before merging.
- Before starting work each day: `git pull` on `main`.

## 4. Versions and tags

- `v0.MINOR.0` is created at the end of each milestone or sprint (`v0.1.0` = Milestone 1).
- `v0.x.PATCH` is for small corrections to a milestone.
- `v1.0.0` is the first complete release.
- Tags are annotated: `git tag -a v0.2.0 -m "Milestone 2: disk, process and driver scanners"`.
- Do not keep old copies of files to represent versions. Use `git log` and the tags.
- Every tag gets an entry in `CHANGELOG.md`.

## 5. Updating requirements

The requirements document changes as the project goes on. When it does:

1. Edit `docs/requirements/requirements.docx`.
2. Export it again to `requirements.pdf` (same name, overwrite).
3. Note the change in `CHANGELOG.md` under the next version.
4. Commit both files together, e.g. `docs: move FR-20 to Should after sprint 2 review`.

## 6. Testing fixes

Never run fixes on your own machine while developing. Use the shared Windows VM image, take a snapshot, break something on purpose, run the fix, then run the undo and confirm the original state is back.
