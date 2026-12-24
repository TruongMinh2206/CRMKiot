import tempfile, unittest, sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import release as r


class Checks(unittest.TestCase):
    def test_ci(self):
        run = dict(head_branch="main", event="push", head_sha="abc", status="completed", conclusion="success")
        self.assertTrue(r.approved([run], "abc"))
        self.assertFalse(r.approved([], "abc"))
        for key in run:
            self.assertFalse(r.approved([{**run, key:"wrong"}], "abc"))

    def test_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with self.assertRaises(ValueError):
                r.snapshot(base, base / "out")

    def test_failed_release(self):
        for changed in (True, False):
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                db = base / "data/crm.db"
                (base / "data/files").mkdir(parents=True)
                (base / "backups").mkdir()
                (base / "current.sha").write_text("a"*40)
                with closing(sqlite3.connect(db)) as c:
                    c.execute("create table demo(id)")
                def deploy(root, tag, action, *args):
                    if tag == "b"*40 and action == "up":
                        if changed:
                            with closing(sqlite3.connect(db)) as c:
                                c.execute("create table migrated(id)")
                        raise RuntimeError()
                with patch.object(r, "compose", side_effect=deploy) as mock:
                    with self.assertRaises(RuntimeError):
                        r.switch(base, "b"*40)
                    self.assertEqual(mock.call_args.args[2], "down" if changed else "up")
                    self.assertTrue((base / "blocked").exists())
                    self.assertEqual((base / "current.sha").read_text(), "a"*40)
