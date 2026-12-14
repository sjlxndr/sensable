# Spec: a docs index, working anchors, and architecture.md as the app is

Status: implemented (PR #302)

Issues: [#264](https://github.com/sjlxndr/sensable/issues/264) (docs index and broken heading
anchors), [#299](https://github.com/sjlxndr/sensable/issues/299) (architecture.md section 1
describes a Zigbee2MQTT-only app), [#301](https://github.com/sjlxndr/sensable/issues/301) (three
places say only the proxy publishes ports).

## Audience

- **A newcomer who has just read the README** and opens `docs/`. They want the few documents
  that help them run Sensable, in order, and to know which of the other hundred or so files they
  can skip.
- **A contributor** reading `docs/architecture.md` or `compose.yaml` to learn what the stack is
  and what it exposes. They act on what those files say, so a statement there that is too broad
  sends them wrong.
- **A reader following a link inside `docs/specs/blue-green-standup.md`** who expects it to land
  on the section it names.

## Conflicts

1. **"Label the working notes" against "don't duplicate".** #264 asks for `docs/plans/` and the
   specs' "Requirements as stated by the owner" sections to be labeled as working notes. A label
   in each file repeats the same sentence in every one; a label in the index alone is missed by
   a reader who lands on a spec from a link. Resolved: the index labels them, once.
   `plans/configurability.md` opens with `Status: planning` and `plans/transports-phase2.md`
   says in its first paragraph that it is a research inventory, so each says what it is to a
   reader who lands there. The spec sections stay as they are.
2. **"One short index" against "say what each part is for".** A newcomer needs five links in
   order; the design history needs enough words for a reader to decide to skip it. Resolved: a
   short ordered list first, then one line per folder of history.
3. **Short anchor IDs against GitHub's rendering.** The `{#states}` IDs are short and stable, and
   20 links use them; GitHub ignores the syntax, so the IDs show as literal text and the links
   go nowhere. Rewriting the 20 links to GitHub's generated slugs ties each link to the
   heading's wording. Resolved: keep the short IDs as `<a id>` anchors, which GitHub renders,
   and leave the 20 links as they are.

## Current behavior

1. `docs/` has no index. The README's Documentation section links architecture, the ADR folder,
   hardware day, sign-in providers, exposure, local HTTPS and the API description.
2. `docs/specs/blue-green-standup.md` gives seven headings an explicit ID in the
   `## Heading {#id}` form: `states`, `active-color`, `handoff`, `migrations-and-rollback`,
   `ingress`, `callers` and `deferred`. GitHub shows `{#states}` as part of the heading text and
   creates no anchor named `states`, so the 20 links in that file that point at those IDs are
   broken. No other tracked Markdown file has a broken in-repository anchor link.
3. `docs/architecture.md` section 1 opens "A self-hosted, general-purpose **Zigbee2MQTT
   monitoring and control app**", and its table's Device and Property rows describe Zigbee2MQTT
   devices and `exposes` entries only. ADR-0029 made radios transport plug-ins, with
   Zigbee2MQTT the first and the only one built.
4. The file's title is "Architecture (draft for review)", while its Status line says it was
   accepted on 2026-11-26.
5. Three places say only the proxy publishes ports: the header comment of `compose.yaml`
   ("Only the proxy publishes ports to the Internet"), `docs/architecture.md` section 9 (the same
   sentence), and the label of the "Docker host" subgraph in section 2's diagram ("only the proxy
   publishes ports"). The `zigbee2mqtt` service also publishes its admin frontend, on
   `${SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND:-127.0.0.1}:${SENSABLE_ZIGBEE2MQTT_FRONTEND_PORT:-8080}`:
   loopback by default, a LAN address when the operator sets one (ADR-0007).
6. `docs/release-readiness.md` leaves #263 unticked, though #263 is closed (PR #300;
   `CODE_OF_CONDUCT.md` moved to #298).

## Design

### The index

A new `docs/README.md`, which GitHub shows when someone opens `docs/`:

- **Start here**, in reading order: the top-level README (quick start), `hardware-day.md`,
  `idp/README.md`, `exposure.md`, `local-tls.md`, each with one line on when to read it.
- **Reference**: `architecture.md`, `api/openapi.json`, and the top-level `SECURITY.md`,
  `CONTRIBUTING.md`, `AGENTS.md` and `CHANGELOG.md`.
- **Design history**, which a newcomer can skip: `adr/` (one record per significant decision;
  a superseded record names the one that replaced it), `specs/` (one per change, with a
  `Status:` line; a section or paragraph headed "Requirements as stated by the owner" is the
  owner's request as given, kept as a working note), `plans/` (working plans for work in
  several steps) and `release-readiness.md` (the to-do list before v0.1.0, deleted when it is
  done).

The README's Documentation section gains a first line pointing at `docs/README.md`.

### The anchors

Each `{#id}` suffix in `blue-green-standup.md` is removed from its heading, and an
`<a id="id"></a>` is put at the start of the heading's text (`## <a id="states"></a>The two
container states`). On a line of its own above the heading it would start an HTML block,
which runs to the next blank line and takes the heading with it as raw text. The 20 links are
unchanged.

### architecture.md

- Section 1 says Sensable is a self-hosted monitoring and control app for sensors and switches,
  whose radios are transport plug-ins (links written from `docs/`:
  `adr/0029-radios-as-transport-plug-ins.md` and `specs/transports.md`), with Zigbee2MQTT the
  first and the only one built. The table's Device and Property rows name the transport as the
  source and keep Zigbee2MQTT as the example.
- The title drops "(draft for review)".
- Section 9's first bullet is reworded whole, both sentences: only the proxy publishes ports to
  the Internet (the operator's own proxy, with `SENSABLE_TLS=proxy`); with the `zigbee` profile
  on, the Zigbee2MQTT admin frontend is published too, on loopback or on a LAN address the
  operator sets; every other service is on internal networks. The diagram's subgraph label
  names the same exception, briefly.

### compose.yaml

The header comment names the same exception, with the `zigbee` profile, in the sentence that
says only the proxy publishes ports to the Internet. Comment only; no service changes.

### release-readiness.md

#263 and #264 are ticked, #264 in this PR as the file asks ("tick an item here in the PR that
closes it"); #263's tick was missed by PR #300.

## Acceptance criteria

1. `docs/README.md` exists and has the three parts the Design names, in
   that order, with the five Start here documents in the order given.
2. Every relative link in `docs/README.md` resolves to a tracked file or folder.
3. The README's Documentation section links `docs/README.md` first.
4. No tracked Markdown file contains a heading with a `{#...}` suffix.
5. Every in-repository link with a `#fragment` in a tracked Markdown file resolves to a heading
   slug GitHub generates or an `<a id>` in the target file. Checked by a scratch script over
   `git ls-files '*.md'`; it reports 20 broken before the change and 0 after.
6. `docs/architecture.md` section 1 does not call Sensable a Zigbee2MQTT app, names transports
   as plug-ins with Zigbee2MQTT the first, and links ADR-0029 and `specs/transports.md`.
7. The title of `docs/architecture.md` is "Architecture".
8. `git grep -n -i 'only the proxy publishes' -- ':!docs/specs/docs-index.md'` prints only
   lines that also name the Zigbee2MQTT frontend (or Z2M frontend). ADR-0012's line already
   does; the edits keep the exception on the same line as the phrase.
9. `docs/release-readiness.md` ticks #263 and #264.
10. `.github/local-suite` passes on the head (through `merge-queue --attest-only`).

## Out of scope

- Renaming the nine ADR and spec files with "zbui" in their names (#264 lists it as optional).
- Rewording the specs' "Requirements as stated by the owner" sections, or adding a label to each.
- Other content of `docs/architecture.md` beyond sections 1, 2's subgraph label, 9's first
  bullet and the title.
- `CODE_OF_CONDUCT.md` (#298).
- Calling the Zigbee2MQTT frontend "LAN only" by default, though it binds to loopback
  (`docs/architecture.md` section 8, the `zigbee2mqtt` ports comment in `compose.yaml`,
  `.env.example`): [#303](https://github.com/sjlxndr/sensable/issues/303).
- A test in the suite that checks anchors.

## Deferred

None.

## Assumptions

- The "zbui" files keep their names: ADRs are a record of their time (ADR-0013 is the old
  name's own record), renaming breaks outside links, and stubs would be a second copy of each.
- No anchor test joins the suite: it would need its own copy of GitHub's slug rules, which can
  drift from GitHub's and fail on a correct link. The scratch check in criterion 5 proves this
  change; the one source of these breaks, `{#id}` headings, is checked by criterion 4.
- The diagram label stays short: "only the proxy publishes ports, plus the Z2M frontend on
  loopback or LAN".
- The `{#id}` form appears only in `blue-green-standup.md` (and in `release-readiness.md`'s
  description of #264, which is prose, not a heading).
- No Threat model: this change handles no data from outside the repository.
- No CHANGELOG entry: CONTRIBUTING asks for one for what a user or operator would notice, and
  nothing here changes what the stack does; the docs index is linked from the README.
