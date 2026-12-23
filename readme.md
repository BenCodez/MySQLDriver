# MySQLDriver

Bundles JDBC drivers for MySQL, MariaDB, PostgreSQL and SQLite in a plugin for Spigot,
Paper/Folia, BungeeCord and Velocity.

SQLite JDBC 3.53.4.0 and its native binaries are packaged in MySQLDriver, not
in consuming plugins. No SQLite connection or native extraction is started by
MySQLDriver's entry points; Xerial loads the appropriate native when a consumer
opens its first SQLite connection. Consumers must be able to see the provider's
classes (declare the appropriate optional plugin dependency and verify JDBC class
identity). Prefer an already available platform SQLite driver; installing this
plugin is optional for servers that already provide a compatible driver. A
missing or incompatible driver must be reported rather than changing storage.

## NeoForge 1.21.1

On a Minecraft 1.21.1 dedicated server running NeoForge and Java 21, put
`NeoForge-MySQLDriver-<version>.jar` alongside VotingPlugin in `mods/` and
restart. This mod supplies SQLite JDBC and MySQL Connector/J 26.10.0 for
MySQL Server 8.4 and later. The separate
`MySQLDriver-<version>.jar`
supplies all four drivers on Bukkit and proxies and belongs in `plugins/`.

The published v1.0 release predates NeoForge support. Until the first release
with a NeoForge asset, the [PR builds](https://github.com/BenCodez/MySQLDriver/actions/workflows/release.yml)
provide the tested pair in the `verified-neoforge-mods` artifact.

The NeoForge mod ID is `mysqldriver`. Its `lowcodefml` descriptor registers a
mod with no Java entry point. NeoForge loads the upstream drivers through its
Jar-in-Jar metadata. A consumer mod can use `org.sqlite.JDBC` with a
`jdbc:sqlite:` URL or `com.mysql.cj.jdbc.Driver` with a `jdbc:mysql:` URL.
The provider opens a connection only when a consumer requests one.

VotingPlugin’s NeoForge player storage uses SQLite. Its native library is
included and loads on the first connection, so an installed provider works
offline. Other mods can use Connector/J with their configured MySQL server.

## Build

Use JDK 21 and Maven 3.9:

```sh
mvn --batch-mode --no-transfer-progress -f MySQLDriver/pom.xml clean verify
```

The build produces `MySQLDriver/target/MySQLDriver.jar` for Bukkit and proxies
and `MySQLDriver/target/MySQLDriver-neoforge.jar` for NeoForge. The release
workflow stages those files as `MySQLDriver-<version>.jar` and
`NeoForge-MySQLDriver-<version>.jar`, each with its own SHA-256 checksum.

## Versioned GitHub releases

Before publishing, a repository administrator should enable **Settings →
General → Releases → Enable release immutability**. See GitHub's
[immutable release setup guide](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/establish-provenance-and-integrity/prevent-release-changes).
This is a repository setting, not something this workflow enables. It applies to
future published releases, so enable it before publishing. Restrict release tag
creation to trusted maintainers using the repository's chosen tag rules.

1. Choose a fresh stable version (this branch uses `1.1`). Update the
   version in `MySQLDriver/pom.xml`, `Resources/plugin.yml`, `Resources/bungee.yml`
   (both under `MySQLDriver/`), and the Velocity `@Plugin` annotation in
   `MySQLDriver/src/com/bencodez/mysqldriver/velocity/MySQLDriverVelocity.java`.
2. Merge the reviewed commit after the build, NeoForge dedicated-server check,
   and Windows and Linux ARM64 JDBC checks pass.
3. On GitHub, open **Actions → Build and release → Run workflow**. Leave the
   branch set to **master**, enter the same version **without** the `v` prefix
   (for example, `1.1`), and click **Run workflow**.
4. The workflow validates the branch and version, builds and verifies the actual
   plugin and NeoForge JARs, stages both JARs and their checksums, and retains
   the files as a run artifact for 30 days. A dedicated NeoForge server and the
   native JDBC checks run against these staged files. After they pass, the publishing job creates
   `v<version>` at the exact built commit, uploads the staged files to a draft
   release, checks the tag again, and only
   then publishes. Watch that run finish, then find the assets under **Releases**.

No local Git commands or extra token secret are needed for the web flow. It uses
`GITHUB_TOKEN`; repository rules must permit that token to create new release
tags. It never moves an existing tag. An existing lightweight or annotated tag is
accepted only when it resolves to the exact commit built by this run.

The web flow does not change project versions for you: commit and merge all four
version updates first. The workflow checks that the Maven version, requested
version/tag and all packaged plugin descriptors agree, and that all three plugin
entry points, all four JDBC drivers, SQLite native targets and JDBC service providers are present. Only manual runs
from `master` and version-tag pushes can publish; ordinary PR and `master` push
builds cannot. Write permission is granted only to the publishing job.

### Alternative: push a tag

You can still create and push a new tag pointing to the reviewed commit:

```sh
git tag -a v1.1 -m "MySQLDriver 1.1" <commit>
git push origin v1.1
```

That tag push uses the same build, verification and draft-then-publish flow. Both
entry points share a per-tag concurrency group. Tags created by `GITHUB_TOKEN`
do not start another tag-push workflow, so the manual run publishes its own assets.

### Consumers

Pin the versioned release asset URL and the SHA-256 of that release together.
The workflow publishes each new version by tag and leaves GitHub’s **Latest**
release on v1.0 for existing VotingPlugin Velocity installations. Those installers
select the latest plugin asset and trust the v1.0 checksum. Keep v1.0 as Latest
while supporting those clients. New installers can adopt the versioned 1.1
asset and its approved checksum independently.
For new integrations, use an immutable asset URL with its matching digest.
For example, the published `v1.0` asset path is
`https://github.com/BenCodez/MySQLDriver/releases/download/v1.0/MySQLDriver-1.0.jar`.
Download the matching `.jar.sha256` file and run:

```sh
sha256sum --check MySQLDriver-1.0.jar.sha256
```

### Failed runs and retries

The workflow never overwrites any existing release, including a draft. If no
release was created, use **Re-run failed jobs** on the original run to reuse the
retained build artifact and exact commit, even if `master` has advanced. If the
tag was already created, the job reuses it only when it still points to that
commit. Starting a new manual run builds the currently selected `master` commit
and will reject an existing tag for another commit. If creation/upload/publishing
failed after making a draft, inspect that draft and the run artifact first. A maintainer can finish uploading the exact
retained files and publish it with **Set as the latest release** cleared, or
delete only the incomplete **draft** (keep the
tag) before rerunning the failed publishing job. Do not publish a partial draft.
If the release is already published, leave it untouched; a retry deliberately
stops. Fixes require a new version and tag. Rebuilding a tag later is not guaranteed
to produce identical bytes because build dependencies include snapshots.

To run the release-script regression tests locally:

```sh
python3 -m unittest discover -s .github/tests -v
```
