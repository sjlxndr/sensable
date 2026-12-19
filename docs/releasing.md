# Cutting a release

**Audience:** the maintainer cutting a release. Each step is one action; a release that fails a
step stops there.

1. **The release pull request.** On a `chore/release-<version>` branch, set `version` in
   `app/pyproject.toml` to the release's `MAJOR.MINOR.PATCH`, move `CHANGELOG.md`'s
   `## [Unreleased]` entries under `## [<version>] - <date>` (leaving an empty `Unreleased`), and
   merge it with `merge-queue`. It merges with a merge commit, which `.github/check-attested`
   needs.
2. **A pre-release tag first.** On that merge commit, the head of `main`:

   ```bash
   git fetch origin && git tag v<version>-rc.1 origin/main && git push origin v<version>-rc.1
   ```

   The tag's `MAJOR.MINOR.PATCH` must equal `app/pyproject.toml`'s, or `.github/release-check`
   refuses it.
3. **Read the run.** The `Release images` workflow (`.github/workflows/release.yml`) runs on the
   tag: `check`, then `build` for amd64 and arm64, then `scan` for each, then `publish`. Each
   `scan` job's summary, on the run's page, counts the image's known vulnerabilities and lists
   any High or Critical that has a fix, which stops the release; its `scan-report-<leg>`
   artifact holds every match as Grype's JSON, in a file named `output`
   (`gh run download <run id> -n scan-report-0`).

   ```bash
   gh run list --workflow release.yml --limit 1
   gh run watch <run id>
   ```
4. **Pull it as a stranger would.** Signed out of GHCR (`docker logout ghcr.io`):

   ```bash
   docker pull ghcr.io/sjlxndr/sensable:<version>-rc.1
   ```

   If it is refused as unauthorized, GHCR created the package private: on GitHub, open the
   package's settings (Your profile, Packages, `sensable`, Package settings) and change its
   visibility to public, once, then pull again.
5. **Check the image.**

   ```bash
   gh attestation verify oci://ghcr.io/sjlxndr/sensable:<version>-rc.1 --repo sjlxndr/sensable
   docker buildx imagetools inspect ghcr.io/sjlxndr/sensable:<version>-rc.1   # amd64 and arm64
   docker run --rm --entrypoint sh ghcr.io/sjlxndr/sensable:<version>-rc.1 \
     -c 'ls /usr/share/doc/sensable /usr/share/doc/*/copyright | head'
   ```
6. **The release tag.** On the same commit, `v<version>`, pushed the same way, then steps 3 to 5
   for it.
7. **The GitHub release.** From the changelog's section for the version:

   ```bash
   gh release create v<version> --title v<version> --notes-file <the section, saved to a file>
   ```

A run that fails before `publish` leaves nothing tagged under the version. A failure the commit
did not cause, such as a runner or registry error, is re-run from the run's page (Re-run failed
jobs), within a day of the builds: they keep their digests for a day, and a later `publish`
re-run has none to join, so it needs the next pre-release tag instead. One the commit caused, or
a refusal by `check`, is fixed in a pull request, and the next pre-release (`-rc.2`) is cut from
its merge.

A `scan` failure means the build missed a fix. In a Debian package, a rebuild picks it up; in a
base image, a pull request moving the base image's pin brings it. Then cut the next tag from
`main`: after a pre-release, the next pre-release; after the release tag itself, which then
published nothing, the next patch version, through a new release pull request (step 1).
