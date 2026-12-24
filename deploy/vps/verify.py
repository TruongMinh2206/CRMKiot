"""Temporary offline Compose exercise. Run as root on the VPS only."""
import os, sqlite3, tempfile, secrets, subprocess
from contextlib import closing
from pathlib import Path
import release as r

os.umask(0o077)
sha = r.read("git", "-C", r.HERE / "src", "rev-parse", "HEAD")
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    (base / "backups").mkdir()
    data = base / "data"
    files = data / "files"
    files.mkdir(parents=True)
    (files / "demo").write_text("sample")
    with closing(sqlite3.connect(data / "crm.db")) as c:
        c.execute("create table v3_probe(val)")
        c.execute("insert into v3_probe values(42)")
        c.commit()
    for path in [data, files, *data.rglob("*")]:
        os.chown(path, 10001, 10001)
    (base / "crm.env").write_text("CRM_ENV=test\nSECRET_KEY=" + secrets.token_hex(32) +
                                  "\nADMIN_PASSWORD=" + secrets.token_hex(32) + "\n")
    try:
        r.switch(base, sha)
        try:
            r.switch(base, "0"*40)
        except subprocess.CalledProcessError:
            assert (base / "blocked").exists()
        else:
            raise RuntimeError("missing image should have failed")
        with closing(sqlite3.connect(data / "crm.db")) as c:
            assert c.execute("select val from v3_probe").fetchone() == (42,)
        assert (files / "demo").read_text() == "sample"
        assert (base / "current.sha").read_text().strip() == sha
        assert len(list((base / "backups").glob("*/files/demo"))) == 2
        r.compose(base, sha, "exec", "-T", "crm", "python", "-c",
                  "import urllib.request,json; assert json.load(urllib.request.urlopen('http://localhost:8000/health'))['test']")
        print("PASS: backup, failed update, rollback, DB, files and health")
    finally:
        r.compose(base, sha, "down")
