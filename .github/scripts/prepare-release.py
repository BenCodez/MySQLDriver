"""Validate the shaded plugin and stage versioned, byte-for-byte release assets."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tomllib
import xml.etree.ElementTree as ET
import zipfile


DRIVERS = ("com.mysql.cj.jdbc.Driver", "org.mariadb.jdbc.Driver", "org.postgresql.Driver", "org.sqlite.JDBC")
SQLITE_NATIVE_PATHS = tuple(
    f"org/sqlite/native/{target}/{name}"
    for name, targets in (
        ("libsqlitejdbc.so", ("FreeBSD/aarch64", "FreeBSD/x86", "FreeBSD/x86_64",
                              "Linux/aarch64", "Linux/arm", "Linux/armv6", "Linux/armv7",
                              "Linux/ppc64", "Linux/riscv64", "Linux/x86", "Linux/x86_64",
                              "Linux-Musl/aarch64", "Linux-Musl/x86", "Linux-Musl/x86_64")),
        ("libsqlitejdbc.dylib", ("Mac/aarch64", "Mac/x86_64")),
        ("sqlitejdbc.dll", ("Windows/aarch64", "Windows/armv7", "Windows/x86", "Windows/x86_64")),
    )
    for target in targets
)
PLUGIN_CLASSES = (
    "com/bencodez/mysqldriver/spigot/DriverPluginSpigot.class",
    "com/bencodez/mysqldriver/bungee/DriverPluginBungee.class",
    "com/bencodez/mysqldriver/velocity/MySQLDriverVelocity.class",
)


def project_version(project):
    version = ET.parse(project / "pom.xml").getroot().findtext(
        "{http://maven.apache.org/POM/4.0.0}version"
    )
    if not version or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}", version):
        raise ValueError("Use a stable numeric Maven version, such as 1.0 or 1.0.1")
    return version


def select_tag(project, event, ref, requested_version=""):
    if event == "workflow_dispatch":
        if ref != "refs/heads/master":
            raise ValueError("Releases must be dispatched from the master branch")
        if requested_version != project_version(project):
            raise ValueError("Release version must match the Maven version, without the v prefix")
        return f"v{requested_version}"
    if event == "push" and ref.startswith("refs/tags/"):
        tag = ref.removeprefix("refs/tags/")
        if tag != f"v{project_version(project)}":
            raise ValueError("Release tag must match the Maven version")
        return tag
    return ""


def validate_neoforge(project, version):
    target = project / "target"
    properties = ET.parse(project / "pom.xml").find("{*}properties")
    libraries = (
        ("org.xerial", "sqlite-jdbc", properties.findtext("{*}sqlite.version"),
         ("org/sqlite/JDBC.class", *SQLITE_NATIVE_PATHS)),
        ("com.mysql", "mysql-connector-j", properties.findtext("{*}neoforge.mysql.version"),
         ("com/mysql/cj/jdbc/Driver.class",)),
        ("com.google.protobuf", "protobuf-java", properties.findtext("{*}neoforge.protobuf.version"),
         ("com/google/protobuf/MessageLite.class",)),
    )
    with zipfile.ZipFile(target / "MySQLDriver-neoforge.jar") as mod:
        descriptor = tomllib.loads(mod.read("META-INF/neoforge.mods.toml").decode())
        if not any(entry["modId"] == "mysqldriver" and entry["version"] == version
                   for entry in descriptor["mods"]):
            raise ValueError("NeoForge mod ID or version mismatch")
        metadata = json.loads(mod.read("META-INF/jarjar/metadata.json"))["jars"]
        if len(metadata) != len(libraries):
            raise ValueError("Unexpected NeoForge Jar-in-Jar dependencies")
        expected_files = ["META-INF/MANIFEST.MF", "META-INF/neoforge.mods.toml", "META-INF/jarjar/metadata.json"]
        for group, artifact, library_version, required in libraries:
            path = f"META-INF/jarjar/{artifact}-{library_version}.jar"
            expected_files.append(path)
            expected = {
                "identifier": {"group": group, "artifact": artifact},
                "version": {"range": f"[{library_version}]", "artifactVersion": library_version},
                "path": path, "isObfuscated": False,
            }
            if expected not in metadata:
                raise ValueError(f"NeoForge metadata does not match the Maven dependency {artifact}")
            payload = mod.read(path)
            if payload != (target / "neoforge" / path).read_bytes():
                raise ValueError(f"NeoForge does not contain the original Maven copy of {artifact}")
            with zipfile.ZipFile(io.BytesIO(payload)) as nested:
                if any(nested.getinfo(name).file_size == 0 for name in required) or nested.testzip():
                    raise ValueError(f"Incomplete NeoForge library: {artifact}")
                if artifact == "sqlite-jdbc":
                    version_record = f"META-INF/maven/{group}/{artifact}/pom.properties"
                    version_line = f"version={library_version}"
                else:
                    version_record = "META-INF/MANIFEST.MF"
                    version_line = f"Bundle-Version: {library_version}"
                if version_line not in nested.read(version_record).decode().splitlines():
                    raise ValueError(f"NeoForge nested version mismatch: {artifact}")
        if sorted(info.filename for info in mod.infolist() if not info.is_dir()) != sorted(expected_files):
            raise ValueError("Unexpected files in the NeoForge provider")


def prepare(project, tag=""):
    version = project_version(project)
    if tag and tag != f"v{version}":
        raise ValueError(f"Release tag {tag!r} must match Maven version v{version}")

    # maven-jar-plugin's finalName is MySQLDriver; Shade replaces that artifact.
    source = project / "target/MySQLDriver.jar"
    with zipfile.ZipFile(source) as jar:
        if jar.testzip() is not None:
            raise ValueError("Corrupt plugin JAR")
        for entry in (*PLUGIN_CLASSES, *(driver.replace(".", "/") + ".class" for driver in DRIVERS)):
            if entry not in jar.namelist():
                raise ValueError(f"Shaded plugin is missing {entry}")
        for entry in SQLITE_NATIVE_PATHS:
            if entry not in jar.namelist() or jar.getinfo(entry).file_size == 0:
                raise ValueError(f"Shaded plugin is missing SQLite native {entry}")
        if "META-INF/maven/org.xerial/sqlite-jdbc/VERSION" not in jar.namelist():
            raise ValueError("Shaded plugin is missing SQLite version metadata")
        providers = {
            line.split("#", 1)[0].strip()
            for line in jar.read("META-INF/services/java.sql.Driver").decode().splitlines()
        }
        if not set(DRIVERS).issubset(providers):
            raise ValueError("Shaded plugin is missing JDBC service providers")
        for descriptor in ("plugin.yml", "bungee.yml"):
            text = jar.read(descriptor).decode()
            if not re.search(r"(?m)^version:\s*['\"]?" + re.escape(version) + r"['\"]?\s*$", text):
                raise ValueError(f"{descriptor} version must match Maven version {version}")
        if json.loads(jar.read("velocity-plugin.json"))["version"] != version:
            raise ValueError(f"Velocity plugin version must match Maven version {version}")

    neoforge = project / "target/MySQLDriver-neoforge.jar"
    validate_neoforge(project, version)
    destination = project / "target/release"
    destination.mkdir()  # Refuse stale output; Maven clean creates a fresh target.
    plugin = destination / f"MySQLDriver-{version}.jar"
    # Existing Velocity installers select MySQLDriver*.jar from a release.
    for built, artifact in ((source, plugin), (neoforge, destination / f"NeoForge-MySQLDriver-{version}.jar")):
        shutil.copyfile(built, artifact)
        checksum = hashlib.sha256(artifact.read_bytes()).hexdigest()
        artifact.with_suffix(".jar.sha256").write_text(f"{checksum}  {artifact.name}\n", encoding="ascii")
    return plugin


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--select-tag", action="store_true", help="Validate the workflow request before building")
    args = parser.parse_args()
    if args.select_tag:
        tag = select_tag(Path("MySQLDriver"), os.environ["RELEASE_EVENT"],
                         os.environ["RELEASE_REF"], os.environ.get("RELEASE_VERSION", ""))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"tag={tag}\n")
    else:
        print(prepare(Path("MySQLDriver"), os.environ.get("RELEASE_TAG", "")))
