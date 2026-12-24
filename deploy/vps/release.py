"""Host-owned deploy controller. Never execute scripts from the fetched repository."""
import json, os, re, shutil, sqlite3, subprocess, tempfile, urllib.request
from pathlib import Path
from contextlib import closing

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
REPO = "TruongMinh2206/CRMKiot"
URL = f"https://github.com/{REPO}.git"


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def read(*cmd):
    return subprocess.check_output(cmd, text=True).strip()


def head():
    sha = read("git", "ls-remote", URL, "refs/heads/main").split()[0]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Invalid main SHA")
    return sha


def approved(runs, sha):
    return bool(runs) and all(runs[0].get(k) == v for k, v in {
        "head_branch": "main", "event": "push", "head_sha": sha,
        "status": "completed", "conclusion": "success"}.items())


def ci(sha):
    url = (f"https://api.github.com/repos/{REPO}/actions/workflows/vps-ci.yml/runs"
           f"?event=push&branch=main&head_sha={sha}&per_page=1")
    with urllib.request.urlopen(url, timeout=20) as r:
        return approved(json.load(r)["workflow_runs"], sha)


def schema(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        if con.execute("pragma quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite check failed")
        return con.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall()


def snapshot(data, dest):
    if not (data / "crm.db").is_file() or not (data / "files").is_dir():
        raise ValueError("V4 data missing")
    total = 0
    for p in data.rglob("*"):
        if p.is_symlink():
            raise ValueError("Symlinks not supported")
        if p.is_file():
            total += p.stat().st_size
    if shutil.disk_usage(dest.parent).free < total + 2**31:
        raise ValueError("Insufficient backup space")
    shutil.copytree(data, dest)
    dest.chmod(0o700)
    return schema(dest / "crm.db")


def compose(base, sha, *args):
    env = dict(os.environ, CRM_IMAGE="lb-crm:" + sha,
               CRM_ENV_FILE=str(base / "crm.env"), CRM_DATA=str(base / "data"))
    flags = ["-f", HERE / "compose.yaml"]
    if base != BASE:
        flags += ["-f", HERE / "dryrun.yaml"]
    run("docker", "compose", "-p", "lbcrm" if base == BASE else "lbverify",
        *flags, *args, env=env)


def switch(base, sha):
    state = base / "current.sha"
    prev = state.read_text().strip() if state.exists() else ""
    if prev and not re.fullmatch("[0-9a-f]{40}", prev):
        raise ValueError("Invalid previous SHA")
    data = base / "data"
    backup = base / "backups" / (sha + "-" + os.urandom(4).hex())
    if prev:
        compose(base, prev, "stop")
    started = False
    try:
        before = snapshot(data, backup)
        started = True
        compose(base, sha, "up", "-d", "--wait", "--wait-timeout", "100")
        tmp = base / "next.sha"
        tmp.write_text(sha + "\n")
        tmp.replace(state)
    except Exception:
        (base / "blocked").write_text(sha)
        if started:
            compose(base, sha, "down")
        if prev and (not started or schema(data / "crm.db") == before):
            compose(base, prev, "up", "-d", "--wait", "--wait-timeout", "100")
        raise


def main():
    if not (BASE / "enable-deploy").is_file() or (BASE / "blocked").exists():
        print("Deployment disabled")
        return
    if not (BASE / "crm.env").is_file() or not (BASE / "data/crm.db").is_file():
        raise ValueError("Complete V4 first")
    sha = head()
    if (BASE / "current.sha").exists() and (BASE / "current.sha").read_text().strip() == sha:
        return
    if not ci(sha):
        print("Waiting for main CI")
        return
    if shutil.disk_usage(BASE).free < 4 * 2**30:
        raise ValueError("Low disk space")
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        run("git", "clone", "--depth=1", "--single-branch", "-b", "main", URL, tmp)
        if read("git", "-C", tmp, "rev-parse", "HEAD") != sha:
            return
        run("docker", "build", "-t", "lb-crm:" + sha, tmp)
    run("bash", HERE / "smoke.sh", "lb-crm:" + sha)
    if (BASE / "enable-deploy").is_file() and not (BASE / "blocked").exists() and head() == sha:
        switch(BASE, sha)


if __name__ == "__main__":
    os.umask(0o077)
    main()
