---
name: Release
description: Cut a release of strata_monitor - bump the manifest version (semver from the commits since the last tag), commit it on main, create the matching v-tag, push, and prep the GitHub release. Use when asked to "release", "bump the version", "tag a release", or "prepare v0.x.y".
---

# Release

This skill is the maintainer-approved exception to AGENTS.md rule 4 ("the
agent never pushes, merges, tags, or releases"): it may bump, commit on
`main`, tag, and push — but only when the user explicitly asks for a
release, and never without approving the version first. It never merges
`dev` and never creates the GitHub release itself (no `gh` CLI, no token).

## Steps

### 1. Check the ground

```bash
git status --short --branch        # tree must be clean; note current branch
git fetch origin --tags            # may fail offline - continue, but say so
git tag --sort=-v:refname | head -1   # latest tag (vX.Y.Z form)
git log --oneline <last-tag>..origin/main   # what would ship (if fetch worked)
```

If the working tree is dirty, stop and ask. If `main` is behind `origin/main`,
say so; the bump commit must land on top of the pushed `main`.

### 2. Propose the bump (semver)

Read the commit subjects since the last tag (ignore merge commits):

- any `feat(...)` or `feat:` → **minor**
- only `fix(...)` / `fix:` / `docs:` / `test:` → **patch**
- any `!` after the type, or a `BREAKING CHANGE:` footer → **major**

If there are no tags yet, propose `v0.1.0` (initial release) unless the user
says otherwise.

Present the proposal as: current version → proposed version, the reason
(which commits drove it), and the list of commits shipping. **Stop and wait
for the user's approval.** Do not edit any file until they confirm. If they
want a different bump than proposed, use theirs.

### 3. Bump the manifest

The only version to change is in `custom_components/strata_monitor/manifest.json`
(`"version": "X.Y.Z"`). `hacs.json` pins the HA version, not the integration
version — leave it alone. Use the edit tool on the `"version"` line, not sed.

### 4. Commit on main

```bash
git checkout main
git pull --ff-only origin main     # if the network allows
# edit manifest.json, then:
git add custom_components/strata_monitor/manifest.json
git commit -m "chore(strata_monitor): release vX.Y.Z"
```

One commit, one file. Do not include anything else in it.

### 5. Tag

Annotated tag on the bump commit, `v` prefix, no `v` in the manifest:

```bash
git tag -a vX.Y.Z -m "strata_monitor vX.Y.Z"
```

### 6. Push (try, then fall back)

```bash
git push origin main && git push origin vX.Y.Z
```

If it fails (this host currently has no SSH key for GitHub — expect
`Permission denied (publickey)`), do not retry or fiddle with remotes.
Print the exact commands for the maintainer to run from a terminal that has
the key, and stop.

### 7. Prep the GitHub release

Draft release notes from the commit subjects since the last tag, grouped by
type (feat / fix / docs / chore), one line each, skipping merge commits.
Show the draft to the user, then hand them the command (there is no `gh`
CLI on this host):

```bash
gh release create vX.Y.Z --generate-notes
# or, with the drafted notes:
gh release create vX.Y.Z --notes "<draft>"
```

## Rules

- Never bump without explicit user approval of the version number.
- Never force-push, delete tags, or rewrite history — if state is wrong,
  stop and report.
- Never create the GitHub release; only prep the notes and the command.
- If any step fails midway, report exactly what was and wasn't done so the
  maintainer can finish or clean up.
