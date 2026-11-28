"""Verify a locally extracted Windows RC3 using only synthetic records and fresh data directories."""

import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
from urllib.request import ProxyHandler, build_opener

from rail_vehicle.engineering_backup import copy_verified_database
from scripts.run_browser_checks import ROOT, free_port, seed_database, wait_until_healthy


@contextmanager
def portable_session(exe, environment, output, name):
    port = free_port()
    address = f"http://127.0.0.1:{port}"
    with (output / f"{name}.out.log").open("wb") as stdout, (output / f"{name}.err.log").open("wb") as stderr:
        process = subprocess.Popen([exe, "--port", str(port), "--no-browser"], cwd=exe.parent,
                                   env=environment, stdout=stdout, stderr=stderr,
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            wait_until_healthy(process, address, timeout=55)
            yield address
        finally:
            if process.poll() is None:
                try:
                    # This process owns a fresh console group. Never broadcast the event.
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                    process.wait(timeout=18)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=10)
            if process.returncode != 0:
                raise RuntimeError(f"{name}: portable session did not exit normally ({process.returncode})")
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(address+"/_stcore/health", timeout=2):
            raise RuntimeError(f"{name}: service was still listening after exit")
    except OSError:
        pass


def inspect_records(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as database:
        if database.execute("PRAGMA quick_check").fetchall() != [("ok",)] or database.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("SQLite integrity check failed")
        rows = {}
        for name in ("vehicles", "import_batches", "run_samples"):
            records = database.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
            encoded = json.dumps(records, ensure_ascii=False, allow_nan=False).encode("utf-8")
            rows[name] = {"count": len(records), "sha256": sha256(encoded).hexdigest()}
        return rows


def verify(exe, output):
    if os.name != "nt":
        raise RuntimeError("The portable EXE check requires Windows")
    output.mkdir(parents=True, exist_ok=False)
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node is required on the test host for Edge automation")
    browser = {key:value for key,value in os.environ.items() if key in {"PATH", "Path", "SystemRoot", "SYSTEMROOT",
              "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "NODE_PATH", "RAIL_BROWSER_PATH",
              "RAIL_PLAYWRIGHT_MODULE"}}
    system = os.environ["SystemRoot"]
    base = {**browser,"PATH": str(Path(system) / "System32"), "PYTHONIOENCODING":"utf-8", "AI_ENABLED":"false"}
    for key in ("Path", "NODE_PATH", "RAIL_BROWSER_PATH", "RAIL_PLAYWRIGHT_MODULE"):
        base.pop(key,None)
    home, restored = output/"隔离 原数据", output/"隔离 恢复副本"
    relative_db = Path("RailVehicle-Lab/data/rail_vehicle.db")
    database, recovered = home/relative_db, restored/relative_db
    seed_database(database)
    expected = inspect_records(database)

    def edge(address, script, directory, *args):
        subprocess.run([node, ROOT / "scripts" / script, address, output / directory, *args],
                       cwd=ROOT, env=browser, check=True, timeout=300)

    source_env = {**base,"LOCALAPPDATA":str(home)}
    subprocess.run([exe,"--check"], cwd=exe.parent, env=source_env, check=True, timeout=45)
    with portable_session(exe,source_env,output,"fresh") as address:
        edge(address,"check_evolution_x_browser.cjs","fresh-edge")
    recovered.parent.mkdir(parents=True)
    backup_hash = copy_verified_database(database,recovered)
    if inspect_records(recovered) != expected:
        raise RuntimeError("Backup did not preserve the synthetic source records")
    with portable_session(exe,{**base,"LOCALAPPDATA":str(restored)},output,"restored") as address:
        edge(address,"check_evolution_x_browser.cjs","restored-edge","--verify-restart")
        edge(address,"check_evolution_x_browser.cjs","solver-edge","--verify-solver")
        edge(address,"check_twin_assembly_browser.cjs","twin-edge")
    if inspect_records(recovered) != expected or inspect_records(database) != expected:
        raise RuntimeError("The original or restored core records changed during smoke tests")
    report = {"scope":"local Windows x64 and isolated synthetic data; no external device",
              "startup_exit_restart":True,"restore_backup_sha256":backup_hash,"sqlite":expected,
              "new_assembly_from_extracted_glb":True,"solver_cross_check_and_pdf":True,"cloud_calls":0}
    (output/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    verify(args.exe.resolve(strict=True),args.output.resolve())
