"""Exercise installed production jars on a clean Linux NeoForge 21.1.211 server."""
import argparse
import base64
import contextlib
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import time
import uuid


NEOFORGE_ARGS = "@libraries/net/neoforged/neoforge/21.1.211/unix_args.txt"
STARTED = "VotingPlugin NeoForge started; reward replay active; proxy delivery active"


def local_ports():
    with contextlib.ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
        for listener in sockets:
            listener.bind(("127.0.0.1", 0))
        return [listener.getsockname()[1] for listener in sockets]


def write_config(work, game_port, backend_port, proxy_port):
    (work / "eula.txt").write_text("eula=true\n")
    (work / "server.properties").write_text(
        f"server-ip=127.0.0.1\nserver-port={game_port}\nonline-mode=false\n"
        "level-type=minecraft:flat\nview-distance=3\nsimulation-distance=3\n")
    config = work / "config/votingplugin"
    config.mkdir(parents=True)
    (config / "Config.yml").write_text("DataStorage: SQLITE\nAllowUnjoined: true\nProcessRewards: false\n")
    (config / "VoteSites.yml").write_text("VoteSites:\n  Test:\n    Enabled: true\n    ServiceSite: Acceptance\n")
    (config / "BungeeSettings.yml").write_text(
        "UseBungeecord: true\nBungeeMethod: SOCKETS\nServer: backend\nSocketAuthenticationKeyFile: socket.key\n"
        f"BungeeServer:\n  Name: proxy\n  Host: 127.0.0.1\n  Port: {proxy_port}\n"
        f"SpigotServer:\n  Host: 127.0.0.1\n  Port: {backend_port}\n")
    for name in ("secretkey.key", "socket.key"):
        (config / name).write_bytes(base64.b64encode(secrets.token_bytes(32)))
    return config


@contextlib.contextmanager
def running_server(work, boot, driver):
    log_path = work / f"boot-{boot}.log"
    with log_path.open("w") as log:
        classes = work / f"boot-{boot}-classes.log"
        server = subprocess.Popen(["java", "-Xms512m", "-Xmx1800m",
                                   f"-Xlog:class+load=info:file={classes.name}", NEOFORGE_ARGS, "nogui"],
                                  cwd=work, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError(f"Server exited during startup; see {log_path}")
                if STARTED in log_path.read_text():
                    break
                time.sleep(0.5)
            else:
                raise TimeoutError(f"VotingPlugin did not start; see {log_path}")
            with classes.open() as loaded:
                source = next((line.strip() for line in loaded if " org.sqlite.JDBC source: " in line), "")
            if f"/mods/{driver.name}%" not in source or "/META-INF/jarjar/sqlite-jdbc-" not in source:
                raise AssertionError(f"Unexpected JDBC source in {classes}: {source!r}")
            print(source, flush=True)
            yield
            server.stdin.write(b"stop\n")
            server.stdin.flush()
            if server.wait(timeout=90) != 0 or "VotingPlugin NeoForge stopped" not in log_path.read_text():
                raise RuntimeError(f"Server shutdown failed; see {log_path}")
        finally:
            server.stdin.close()
            if server.poll() is None:
                server.kill()
                server.wait()


def check_missing_provider(work, libraries, votingplugin):
    server = work / "without-provider"
    server.mkdir()
    (server / "libraries").symlink_to(libraries, target_is_directory=True)
    mods = server / "mods"
    mods.mkdir()
    shutil.copyfile(votingplugin, mods / votingplugin.name)
    config = write_config(server, *local_ports())
    log_path = work / "boot-without-provider.log"
    with log_path.open("w") as log:
        # Minecraft can exit normally after reporting a server-thread startup failure.
        subprocess.run(["java", "-Xms512m", "-Xmx1800m", NEOFORGE_ARGS, "nogui"],
                       cwd=server, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=300)
    output = log_path.read_text()
    if ("SQLite JDBC is unavailable. Install the MySQLDriver NeoForge mod" not in output
            or "ClassNotFoundException: org.sqlite.JDBC" not in output or STARTED in output):
        raise AssertionError(f"Expected VotingPlugin to stop for a missing SQLite provider; see {log_path}")
    if (config / "VotingPlugin.db").exists():
        raise AssertionError("VotingPlugin created its database without the SQLite provider")
    print("Missing driver reported on a clean server before database creation.", flush=True)


def check_votes(config, player_id, expected):
    db = config / "VotingPlugin.db"
    # The test driver only reads. All persisted records must be written by the mod.
    with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT PlayerName, DeferredVotes FROM VotingPlugin_NeoForgeUsers WHERE UUID = ?",
            (player_id,)).fetchall()
        if len(rows) != 1 or rows[0][0] != "SQLiteTest":
            raise AssertionError(f"Expected one SQLiteTest user row, got {rows!r}")
        vote_ids = [line.split("|")[1] for line in rows[0][1].splitlines()]
        if vote_ids != expected:
            raise AssertionError(f"Expected persistent vote IDs {expected}, found {vote_ids}")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise AssertionError("Vote database failed integrity_check")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path, help="directory populated by the official NeoForge installer")
    parser.add_argument("driver", type=Path, help="staged NeoForge-MySQLDriver-<version>.jar release asset")
    parser.add_argument("votingplugin", type=Path, help="VotingPlugin mod jar without SQLite")
    parser.add_argument("work", type=Path, help="new directory for this run and its server logs")
    args = parser.parse_args()
    if not re.fullmatch(r"NeoForge-MySQLDriver-[0-9]+\.[0-9]+(?:\.[0-9]+)?\.jar", args.driver.name):
        parser.error("pass the staged NeoForge-MySQLDriver-<version>.jar release asset")
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    libraries = (args.installation / "libraries").resolve(strict=True)
    (work / "libraries").symlink_to(libraries, target_is_directory=True)
    mods = work / "mods"
    mods.mkdir()
    driver = mods / args.driver.name
    votingplugin = mods / "VotingPlugin.jar"
    for source, installed in ((args.driver, driver), (args.votingplugin, votingplugin)):
        shutil.copyfile(source, installed)
        with installed.open("rb") as jar:
            print(f"{installed.name} SHA-256 {hashlib.file_digest(jar, 'sha256').hexdigest()}", flush=True)
    game_port, backend_port, proxy_port = local_ports()
    config = write_config(work, game_port, backend_port, proxy_port)

    gson = libraries / "com/google/code/gson/gson/2.10.1/gson-2.10.1.jar"
    classpath = os.pathsep.join(str(p) for p in (work, votingplugin, gson))
    sender = Path(__file__).with_name("SendVotes.java")
    subprocess.run(["javac", "-proc:none", "-cp", classpath, "-d", str(work), str(sender)], check=True)
    player_id = str(uuid.uuid4())
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    send = ["java", "-cp", classpath, "SendVotes", str(config), str(backend_port), str(proxy_port), player_id]

    with running_server(work, 1, driver):
        subprocess.run([*send, first], check=True, timeout=45)
        check_votes(config, player_id, [first])
    with running_server(work, 2, driver):
        check_votes(config, player_id, [first])
        subprocess.run([*send, first, second], check=True, timeout=60)
    check_votes(config, player_id, [first, second])
    check_missing_provider(work, libraries, votingplugin)
    print(f"SQLite persisted both votes across restart and deduplicated the replay. Server logs: {work}")


if __name__ == "__main__":
    main()
