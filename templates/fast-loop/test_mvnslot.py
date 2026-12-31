"""Tests for mvnslot.sh with a lock folder of their own (never the user's real slots)."""
import os
import pathlib
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SLEEP = """#!/bin/bash
touch "$DIR/waiting.$PPID"
exec "$REAL_SLEEP" 0.05
"""
# One build: it marks its start and waits to be released, for at most 60 s.
BUILD = 'touch "$DIR/started.$$"; for _ in $(seq 1200); do [ -f "$DIR/go" ] && exit 7; "$REAL_SLEEP" 0.05; done'


class MvnSlotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.runtime, self.bin = self.root / "runtime", self.root / "bin"
        self.runtime.mkdir()
        self.bin.mkdir()
        self.locks = self.runtime / f"mvnslot-{os.getuid()}"
        self.env = dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime), DIR=str(self.root),
                        REAL_SLEEP=shutil.which("sleep"), PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}")
        self.stub("sleep", SLEEP)

    def stub(self, name, text):
        (self.bin / name).write_text(text, encoding="utf-8")
        (self.bin / name).chmod(0o755)

    def copy(self, name):
        (self.root / name).mkdir()
        return shutil.copy(HERE / "mvnslot.sh", self.root / name)

    def run_script(self, *command):
        return subprocess.run([str(HERE / "mvnslot.sh"), *command], env=self.env, capture_output=True,
                              text=True, timeout=20)

    def count(self, kind):
        return len(list(self.root.glob(f"{kind}.*")))

    def test_two_copies_share_two_slots(self):
        scripts = [self.copy("one"), self.copy("two")] * 2
        runs = [subprocess.Popen([s, "bash", "-c", BUILD], env=self.env) for s in scripts]
        try:
            end = time.monotonic() + 30
            while self.count("started") < 3 and self.count("waiting") < 2 and time.monotonic() < end:
                time.sleep(0.02)
            self.assertEqual((2, 2), (self.count("started"), self.count("waiting")))
        finally:
            (self.root / "go").touch()
            codes = [r.wait(timeout=60) for r in runs]
        self.assertEqual([7] * 4, codes)
        self.assertEqual(4, self.count("started"))

    def test_a_process_left_behind_does_not_keep_the_slot(self):
        leave = '"$REAL_SLEEP" 60 >/dev/null 2>&1 & echo $!'
        left = []
        try:
            for _ in range(3):  # a kept slot would make the third wait past the 20 s limit
                done = self.run_script("bash", "-c", leave)
                self.assertEqual(0, done.returncode)
                left.append(int(done.stdout))
        finally:
            for pid in left:
                os.kill(pid, signal.SIGKILL)

    def test_the_lock_folder_is_private(self):
        self.assertEqual(0, self.run_script("true").returncode)
        self.assertEqual(0o700, self.locks.stat().st_mode & 0o777)
        self.assertEqual(["mvn1.lock"], [p.name for p in self.locks.iterdir()])

    def refused(self):
        done = self.run_script("touch", str(self.root / "ran"))
        self.assertEqual(77, done.returncode)
        self.assertIn(str(self.locks), done.stderr)
        self.assertFalse((self.root / "ran").exists())

    def test_a_folder_open_to_others_is_refused(self):
        self.locks.mkdir()
        for mode in (0o777, 0o770, 0o705):
            self.locks.chmod(mode)
            self.refused()

    def test_a_link_or_a_file_in_its_place_is_refused(self):
        own = self.root / "own"
        own.mkdir(mode=0o700)
        self.locks.symlink_to(own)
        self.refused()
        self.assertEqual([], list(own.iterdir()))
        self.locks.unlink()
        self.locks.touch(mode=0o600)
        self.refused()

    def test_a_folder_of_another_user_is_refused(self):
        # Another owner needs root, so a stub reports one.
        self.stub("stat", f"#!/bin/bash\necho '{os.getuid() + 1} 700 directory'\n")
        self.refused()
        self.stub("stat", "#!/bin/bash\nexit 1\n")
        self.refused()

    @unittest.skipIf(os.getuid() == 0, "root can write anywhere")
    def test_a_lock_folder_that_cannot_be_written_fails_at_once(self):
        self.locks.mkdir(mode=0o500)
        self.refused()


if __name__ == "__main__":
    unittest.main()
