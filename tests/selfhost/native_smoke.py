"""Local native equivalent of the M1 app smoke, not a Docker Compose test.

Requires separately verified MongoDB and Redis binaries (never downloads/runs against
host services). Starts only disposable loopback processes in a temporary directory.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from pymongo import MongoClient
from pymongo.errors import OperationFailure
import redis

from scripts.selfhost.generate_secrets import generate


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(fn, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if fn():
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError("Timed out waiting for local smoke prerequisite")


def native(mongod, redis_server, *, adventure=False):
    with tempfile.TemporaryDirectory(prefix="avrae-native-") as temp:
        temp = Path(temp)
        directory = temp / "secrets"
        generate(directory)
        root = (directory / "mongo_root").read_text().strip()
        app = (directory / "mongo_app").read_text().strip()
        cache = (directory / "redis_app").read_text().strip()
        key = temp / "mongo.key"
        key.write_text((directory / "mongo_key").read_text())
        key.chmod(0o400)
        (temp / "db").mkdir()
        redis_config = temp / "redis.conf"
        mp, rp, hp = free_port(), free_port(), free_port()
        redis_config.write_text(f'bind 127.0.0.1\nport {rp}\nrequirepass {cache}\ndir {temp}\nsave ""\n')
        redis_config.chmod(0o600)
        procs = []

        def start(args, name, env=None):
            with (temp / (name + ".log")).open("w") as log:
                proc = subprocess.Popen(args, env=env, stdout=log, stderr=subprocess.STDOUT)
            procs.append(proc)
            return proc

        def stop(proc):
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise RuntimeError("Local service failed graceful shutdown")

        try:
            mongo = start(
                [
                    mongod,
                    "--dbpath",
                    str(temp / "db"),
                    "--port",
                    str(mp),
                    "--bind_ip",
                    "127.0.0.1",
                    "--nounixsocket",
                    "--replSet",
                    "avrae-rs",
                    "--keyFile",
                    str(key),
                ],
                "mongo",
            )
            redis_proc = start([redis_server, str(redis_config)], "redis")
            local = MongoClient(f"mongodb://127.0.0.1:{mp}/?directConnection=true", serverSelectionTimeoutMS=800)
            wait_for(lambda: local.admin.command("hello").get("ok"))
            local.admin.command(
                "replSetInitiate", {"_id": "avrae-rs", "members": [{"_id": 0, "host": f"127.0.0.1:{mp}"}]}
            )
            wait_for(lambda: local.admin.command("hello").get("isWritablePrimary"))
            local.admin.command("createUser", "bootstrap_admin", pwd=root, roles=["root"])
            admin = MongoClient(
                f"mongodb://bootstrap_admin:{root}@127.0.0.1:{mp}/admin?directConnection=true",
                serverSelectionTimeoutMS=800,
            )
            admin.avrae.command("createUser", "avrae_app", pwd=app, roles=[{"role": "readWrite", "db": "avrae"}])
            try:
                local.avrae.static_data.find_one()
                raise AssertionError("Anonymous Mongo read was allowed")
            except OperationFailure:
                pass
            local.close()
            admin.close()
            c = redis.Redis(host="127.0.0.1", port=rp, password=cache)
            wait_for(c.ping)
            try:
                redis.Redis(host="127.0.0.1", port=rp).get("anything")
                raise AssertionError("Anonymous Redis read was allowed")
            except redis.exceptions.AuthenticationError:
                pass
            c.close()

            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(temp),
                "AVRAE_SELF_HOSTED": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
            }
            volume = temp / "sourcebooks"
            volume.mkdir(mode=0o700)
            storage = f"from ai_dm import source_volume\nsource_volume.ROOT = Path({str(volume)!r})\n"
            config = (
                "from pathlib import Path\n"
                "from scripts.selfhost.bootstrap import configure, serve\n"
                f"configure(Path({str(directory)!r}), mongo_host='127.0.0.1:{mp}', redis_host='127.0.0.1:{rp}')\n"
            )
            config += storage
            code = config + (
                "from dbot import bot\n"
                "from gamedata.compendium import compendium\n"
                "try:\n"
                f"    bot.loop.run_until_complete(serve(bot, compendium, {hp}))\n"
                "finally:\n"
                "    bot.loop.run_until_complete(bot.close())\n"
            )

            def ready():
                with urllib.request.urlopen(f"http://127.0.0.1:{hp}/ready", timeout=1) as response:
                    return response.status == 200 and response.read() == b"ready"

            scoped = MongoClient(f"mongodb://avrae_app:{app}@127.0.0.1:{mp}/avrae?replicaSet=avrae-rs")
            try:
                scoped.admin.command("usersInfo")
                raise AssertionError("App user unexpectedly has admin privileges")
            except OperationFailure:
                pass
            first_report = None

            def probe_stage(index):
                nonlocal first_report
                bot = start([sys.executable, "-c", code], f"bot-{index}", env)
                wait_for(ready, 40)
                assert scoped.avrae.static_data.count_documents({"key": "books"}) == 1
                assert scoped.avrae.selfhost_health.find_one({"_id": "readiness"})["ok"]
                stage = ("before", "after")[index]
                test = config + f"from tests.selfhost.persistence import run; run({stage!r}, adventure={adventure!r})"
                probe = start([sys.executable, "-c", test], stage, env)
                # The default probe includes the complete managed and CLI scenarios.
                if probe.wait(timeout=420) != 0:
                    raise RuntimeError("Managed persistence checks failed")
                for line in (temp / (stage + ".log")).read_text().splitlines():
                    if line.startswith("PASS "):
                        print(line, flush=True)
                if adventure:
                    return bot
                # Exercise __main__ and real stdin. Only substitute native paths and loopback ports.
                cli = (
                    "from pathlib import Path\nfrom functools import partial\nimport runpy\n"
                    "from scripts.selfhost import bootstrap\n"
                    f"bootstrap.configure = partial(bootstrap.configure, directory=Path({str(directory)!r}), "
                    f"mongo_host='127.0.0.1:{mp}', redis_host='127.0.0.1:{rp}')\n"
                    + storage
                    + "runpy.run_module('ai_dm.stage_source', run_name='__main__')"
                )
                raw = b"Foam.\n" * 180000
                header = dict(
                    scope=dict(guild_id=100000000000000001, channel_id=61001, campaign_id="north"),
                    host_id=5,
                    edition="2014",
                    source_ref="tides",
                    format="txt",
                    rights_ref="host-record",
                    rights="local-processing",
                    sha256=hashlib.sha256(raw).hexdigest(),
                )
                result = subprocess.run(
                    [sys.executable, "-c", cli],
                    input=json.dumps(header).encode() + b"\n" + raw,
                    env=env,
                    capture_output=True,
                    timeout=30,
                )
                assert result.returncode == 0 and result.stdout == b"Staged privately. No gameplay change.\n"
                assert not result.stderr
                assert scoped.avrae.dm_sourcebooks.count_documents({"owner_id": 5, "scope.channel_id": 61001}) == 6
                print("PASS: large stdin CLI entry point and private acknowledgement", stage, flush=True)
                from tests.selfhost.persistence import synthetic_pdf

                # First delivery through the CLI has its own bytes. Replay after restarting all services.
                pdf = synthetic_pdf(pages=3, labelled=True)
                target = {"scope.channel_id": 61002, "owner_id": 5, "origin": "cli"}
                active = scoped.avrae.dm_campaigns.find_one({"scope.channel_id": 61002})
                previous = scoped.avrae.dm_sourcebooks.find_one(target)
                assert bool(previous) == bool(index)
                header.update(
                    scope=dict(header["scope"], channel_id=61002, campaign_id="south"), edition="2024", format="pdf"
                )
                for data, accepted in ((synthetic_pdf(blank=True), False), (pdf, True)):
                    header["sha256"] = hashlib.sha256(data).hexdigest()
                    response = subprocess.run(
                        [sys.executable, "-c", cli],
                        input=json.dumps(header).encode() + b"\n" + data,
                        env=env,
                        capture_output=True,
                        timeout=30,
                    )
                    if accepted:
                        assert response.returncode == 0 and not response.stderr
                        assert response.stdout == b"Staged privately. No gameplay change.\n"
                    else:
                        assert response.returncode and not response.stdout
                        assert response.stderr.startswith(b"No staging acknowledgement.")
                        assert scoped.avrae.dm_sourcebooks.find_one(target) == previous
                assert active and scoped.avrae.dm_campaigns.find_one({"scope.channel_id": 61002}) == active
                record = scoped.avrae.dm_sourcebooks.find_one(target)
                assert scoped.avrae.dm_sourcebooks.count_documents(target) == 1
                assert not index or previous == record
                assert record["pages"] == [1, 2, 3] and (volume / record["object_key"]).read_bytes() == pdf
                print(
                    "PASS: PDF CLI, rejected blank input, preserved compressed original and page references",
                    stage,
                    flush=True,
                )
                # Real module, stdin and private stdout. Read the pre-restart snapshot before retrying.
                extract_cli = cli.replace("ai_dm.stage_source", "ai_dm.extract_source")
                request = dict(**record["declaration"], scope=record["scope"], host_id=5, job_id=record["_id"])

                def invoke(operation, **changes):
                    return subprocess.run(
                        [sys.executable, "-c", extract_cli],
                        input=json.dumps({**request, "operation": operation, **changes}).encode(),
                        env=env,
                        capture_output=True,
                        timeout=30,
                    )

                denied = invoke("extract", host_id=6)
                assert denied.returncode and not denied.stdout and denied.stderr.startswith(b"No private report.")
                if index:
                    assert invoke("status").stdout == first_report
                report = invoke("extract")
                assert not report.returncode and not report.stderr and b"silver drop" not in report.stdout
                records = json.loads(report.stdout)["records"]
                assert [r["page"] for r in records] == [1, 2, 3]
                assert all(r["status"] == "candidate" for r in records)
                assert [r["facts"]["charges"] for r in records] == [0, 1, 2]
                if not index:
                    first_report = report.stdout
                assert report.stdout == first_report == invoke("search", term="glass").stdout
                assert scoped.avrae.dm_campaigns.find_one({"scope.channel_id": 61002}) == active
                print("PASS T20/T21: private module CLI, three PDF pages, refusal and stable search", stage, flush=True)

                # Pack names and descriptions are separate inputs to the private term index.
                pack = scoped.avrae.dm_sourcebooks.find_one(
                    {"scope.channel_id": 61001, "owner_id": 5, "declaration.format": "pack"}
                )
                request = dict(**pack["declaration"], scope=pack["scope"], host_id=5, job_id=pack["_id"])
                replay = invoke("extract")
                assert replay.returncode == 0 and len(json.loads(replay.stdout)["records"]) == 1
                for term in ("mist", "ridge", "leaf"):
                    match = invoke("search", term=term)
                    assert match.returncode == 0 and match.stdout == replay.stdout
                assert json.loads(invoke("search", term="mis").stdout)["records"] == []
                wrong_scope = invoke("search", term="mist", scope=record["scope"], edition="2024")
                assert wrong_scope.returncode and not wrong_scope.stdout
                print(
                    "PASS T20: whole tokens in Pack names and descriptions, scoped search and replay", stage, flush=True
                )
                return bot

            for index in range(2):
                bot = probe_stage(index)
                stop(bot)
                if bot.returncode != 0:
                    raise RuntimeError("Headless app shutdown failed")
                print("PASS: authenticated inherited bot boot/readiness/shutdown", index + 1, flush=True)
                if index == 0:
                    stop(redis_proc)
                    stop(mongo)
                    start(mongo.args, "mongo-restarted")
                    start(redis_proc.args, "redis-restarted")
                    wait_for(lambda: scoped.admin.command("hello").get("isWritablePrimary"))
                    wait_for(c.ping)
                    c.close()
                    print("PASS: disposable replica set and empty Redis restarted", flush=True)
            scoped.close()
            print("PASS: anonymous access denied; app admin denied; fixture remained unique on restart")
        except Exception:
            # Output only nonsensitive messages; logs may contain generated secrets, remain private.
            print("Native smoke failed; inspecting sanitized local logs", file=sys.stderr)
            for name in ("bot-0", "bot-1", "before", "after"):
                path = temp / (name + ".log")
                if path.exists():
                    message = path.read_text()
                    for value in (root, app, cache):
                        message = message.replace(value, "[redacted]")
                    print(message[-2500:], file=sys.stderr)
            raise
        finally:
            for proc in reversed(procs):
                stop(proc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mongod", required=True)
    parser.add_argument("--redis-server", required=True)
    parser.add_argument("--adventure", action="store_true", help="Run the M4 release and T26–T28 adventure scenarios")
    args = parser.parse_args()
    native(args.mongod, args.redis_server, adventure=args.adventure)
