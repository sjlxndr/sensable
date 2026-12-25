---
status: accepted
date: 2026-12-18
---

# Release images are built by a workflow on tags, and installs opt in to them

Sits next to [ADR-0019](0019-local-suite-attested-before-merge.md), whose checks all run on the
owner's computer. The behavior is specified in
[docs/specs/release-images.md](../specs/release-images.md); issue #279.

Superseded in part by [version-from-checkout.md](../specs/version-from-checkout.md) (owner,
2026-12-24): opting in is one setting, `SENSABLE_IMAGE`; the version is the release tag at the
checkout's `HEAD`.

## Audience

Whoever changes how a release is built or published, and whoever wonders why a repository with
no pull request CI has a second workflow.

## Context and Problem Statement

`./sensable` builds the app image from the checkout, which is slow on a small host, and no image
is published (#255 left a README note for v0.1.0). Publishing one needs an amd64 and an arm64
build, a registry and a way for an install to use it, without moving the project's checks off
the owner's computer.

## Considered Options

* A GitHub Actions workflow on each release tag: native amd64 and arm64 runners, pushing to
  GHCR with the workflow's own token, attesting provenance.
* `docker buildx --push` from the owner's computer: arm64 emulated under QEMU, a GHCR token kept
  there, no provenance tied to the repository.

And, for how an install uses the image:

* Opt in: two settings in `.env`; `./sensable` pulls instead of building when the image names a
  registry.
* By default at a release tag: the CLI works out from the checkout's tag whether to pull.

## Decision Outcome

Chosen: the workflow on tags, and opt-in (owner, 2026-12-18, in two answers). The workflow
needs no token on the owner's computer, builds arm64 natively, and ties each image to the
commit and workflow that built it. It runs no test: it publishes only a commit the local suite
attested on `main` (`.github/check-attested`, ADR-0021), so the checks stay in one place, as
ADR-0019 decided. It does scan the image it built for known vulnerabilities before tagging it,
since that image exists only in the run
([release-image-scan.md](../specs/release-image-scan.md)). Opting in leaves every existing
install, the owner's among them, building as before.

### Consequences

* Good: a release installs on a small host without a build; the image is the same for every
  install of that version, and `gh attestation verify` says where it came from.
* Good: no credential for the registry lives outside GitHub.
* Bad: the workflow is tested in full only by pushing a tag; a pre-release tag is its first run.
* Bad: it relies on the repository being public, which makes GitHub's arm64 runners free and
  artifact attestations available; ADR-0019 was written when it was private, with every minute
  billed.
* Bad: a second workflow beside `attested.yml`, whose header, copied unchanged from the local-CI
  template, calls itself the only workflow; it is still the only one that checks anything.
* Bad: an install that opts in has to keep its checkout at the image's tag, since `compose.yaml`
  and `./sensable` come from the checkout and the image from the registry.
