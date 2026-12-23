"""Start real Velocity with VotingPlugin and verify the provider using a separate MySQL connection."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid
from urllib.parse import unquote, urlsplit
import zipfile


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wait_for_log(process, log, phrase):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and process.poll() is None:
        if phrase in log.read_text(errors="replace"):
            return
        time.sleep(0.25)
    raise RuntimeError(f"Velocity did not report {phrase!r}. See {log}")


@contextlib.contextmanager
def velocity(work, jar, label):
    log = work / f"{label}.log"
    with log.open("w") as output:
        proc = subprocess.Popen([
            "java", "-Xms128m", "-Xmx512m", "-Dterminal.jline=false",
            f"-Dorg.sqlite.tmpdir={work / 'sqlite-natives'}",
            f"-Xlog:class+load=info:file={label}-classes.log", "-jar", str(jar),
        ], cwd=work, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT, text=True)
        try:
            wait_for_log(proc, log, "Done (")
            yield proc, log
            proc.stdin.write("shutdown\n")
            proc.stdin.flush()
            if proc.wait(timeout=30):
                raise RuntimeError(f"Velocity shutdown failed. See {log}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdin.close()


def mysql(query):
    return subprocess.check_output([
        "mysql", "--protocol=TCP", "--host=127.0.0.1", "--port", os.environ["MYSQL_PORT"],
        "--user", os.environ["MYSQL_USER"], "--batch", "--skip-column-names",
        "--database", os.environ["MYSQL_DATABASE"], "--execute", query,
    ], text=True).strip()


def check_vote(work, velocity_jar, installed_driver, label, expected):
    # VotingPlugin uses a lowercase offline player name to derive the storage UUID.
    player = "JdbcProbe"
    identity = f"OfflinePlayer:{player.lower()}".encode("utf-8")
    player_id = uuid.UUID(bytes=hashlib.md5(identity).digest(), version=3)
    query = f"SELECT AllTimeTotal,Points FROM VotingPlugin_Users WHERE uuid='{player_id}'"
    with zipfile.ZipFile(installed_driver) as plugin:
        version = json.loads(plugin.read("velocity-plugin.json"))["version"]
    with velocity(work, velocity_jar, label) as (proxy, log):
        wait_for_log(proxy, log, f"Loaded plugin mysqldriver {version} by ")
        wait_for_log(proxy, log, "VotingPlugin velocity loaded")
        class_log = work / f"{label}-classes.log"
        driver_load = next((line for line in class_log.read_text().splitlines()
                            if " com.mysql.cj.jdbc.Driver source: " in line), "")
        source = urlsplit(driver_load.partition(" source: ")[2])
        if source.scheme != "file" or Path(unquote(source.path)).resolve() != installed_driver:
            raise AssertionError(f"Unexpected MySQL driver source: {driver_load!r}")
        print(driver_load, flush=True)
        proxy.stdin.write(f"vpp vote {player} Acceptance {uuid.uuid4()}\n")
        proxy.stdin.flush()
        wait_for_log(proxy, log, f"Vote sent for {player} on Acceptance")
        if list((work / "sqlite-natives").iterdir()):
            raise AssertionError("SQLite native files appeared during a MySQL-only vote")
    totals = mysql(query)
    if totals != f"{expected}\t{expected}":
        raise AssertionError(f"Expected {expected} total votes and points after shutdown, got {totals!r}")


def prepare_proxy(work, velocity_jar, votingplugin):
    plugins = work / "plugins"
    data = plugins / "votingplugin"
    data.mkdir(parents=True)
    shutil.copyfile(votingplugin, plugins / "VotingPlugin.jar")
    (work / "sqlite-natives").mkdir()
    with zipfile.ZipFile(velocity_jar) as runtime:
        config = runtime.read("default-velocity.toml").decode().replace('0.0.0.0:25565', '127.0.0.1:0')
    (work / "velocity.toml").write_text(config)
    (data / "bungeeconfig.yml").write_text(
        "Database:\n  Host: 127.0.0.1\n"
        f"  Port: {int(os.environ['MYSQL_PORT'])}\n"
        f"  Database: {json.dumps(os.environ['MYSQL_DATABASE'])}\n"
        f"  Username: {json.dumps(os.environ['MYSQL_USER'])}\n"
        f"  Password: {json.dumps(os.environ['MYSQL_PWD'])}\n"
        "  DbType: MYSQL\n  UseSSL: false\n  PublicKeyRetrieval: true\n"
        "AutoDownloadMissingDatabaseDriver: true\nOnlineMode: false\nAllowUnJoined: true\n"
        "BungeeManageTotals: true\nPointsOnVote: 1\nBungeeMethod: PLUGINMESSAGING\n")
    return plugins / "MySQLDriver.jar"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("velocity", "votingplugin", "candidate", "work"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    velocity_jar = args.velocity.resolve(strict=True)
    provisioned = work / "provisioned"
    driver = prepare_proxy(provisioned, velocity_jar, args.votingplugin)
    with velocity(provisioned, velocity_jar, "provision") as (proxy, log):
        wait_for_log(proxy, log, "Restart the proxy to finish installation")
        if "Loaded plugin mysqldriver " in log.read_text() or "VotingPlugin velocity loaded" in log.read_text():
            raise AssertionError("SQL started before the proxy restart")
        if mysql("SHOW TABLES LIKE 'VotingPlugin_Users'"):
            raise AssertionError("MySQL user table already exists before provider activation")
    if sha256(driver) != os.environ["APPROVED_DRIVER_SHA256"]:
        raise AssertionError("Provisioned JAR differs from the approved release")
    check_vote(provisioned, velocity_jar, driver, "released", 1)

    preinstalled = work / "preinstalled"
    driver = prepare_proxy(preinstalled, velocity_jar, args.votingplugin)
    shutil.copyfile(args.candidate, driver)
    candidate_digest = sha256(args.candidate)
    check_vote(preinstalled, velocity_jar, driver, "candidate", 2)
    if sha256(driver) != candidate_digest:
        raise AssertionError("Preinstalled staged provider was replaced")
    print(f"Velocity used staged MySQLDriver SHA-256 {candidate_digest}. Both votes persisted.")


if __name__ == "__main__":
    main()
