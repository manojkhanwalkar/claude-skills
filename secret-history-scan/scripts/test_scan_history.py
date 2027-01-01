"""Tests for scan_history.py. Run: python3 -I -m unittest discover -s secret-history-scan/scripts -p 'test_*.py'

Fake secrets are assembled at run time, so this file itself holds nothing a secret scanner
(or GitHub push protection) would flag. Scanner output is captured, never shown.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import scan_history  # noqa: E402

KEY = b"k" * 32
FAKE_AWS = "AKIA" + "Q7XK2M4PZ8RT1VWB"  # 20 chars, AWS access key id shape
FAKE_AWS_2 = "AKIA" + "M3NB8VC2XZ5LK9JH"
FAKE_GH = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
FAKE_GENERIC = "Zt9#qL2v" + "Xw8!rP4kM7"  # random-looking, 18 chars
BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"
END = "-----END " + "RSA PRIVATE KEY-----"
PGP_BEGIN = "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----"


def git(repo, *args, env=None):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                   env={**os.environ, **(env or {})})


def key_file(body_seed: str) -> str:
    return "\n".join([BEGIN, "MIIEow" + body_seed * 8, "q9" + body_seed * 6, END, ""])


class ScanHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "config", "user.name", "Test")
        self.key_path = Path(self.tmp.name) / "scan.key"

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, path, text, message, env=None):
        (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / path).write_text(text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message, env=env)
        return subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def scan(self, **kw):
        return scan_history.scan(self.repo, KEY, **kw)

    def rules(self, **kw):
        return [f["rule"] for f in self.scan(**kw)]

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scan_history.main([*args, "--key-file", str(self.key_path)])
        return code, out.getvalue(), err.getvalue()

    # --- basic detection -------------------------------------------------------------

    def test_finds_a_secret_that_was_deleted_later_and_never_prints_it(self):
        self.commit("config.py", f'AWS_KEY = "{FAKE_AWS}"\n', "add config")
        self.commit("config.py", "AWS_KEY = os.environ['AWS_KEY']\n", "remove key")
        (finding,) = self.scan()
        self.assertEqual(finding["rule"], "aws-access-token")
        self.assertFalse(finding["in_head"])
        self.assertEqual(finding["paths"], ["config.py"])
        self.assertEqual(finding["line"], 1)
        self.assertEqual(finding["masked"], "AKIA…(20 chars)")
        self.assertNotIn(FAKE_AWS, json.dumps(finding))

    def test_reports_the_commit_that_introduced_the_secret(self):
        first = self.commit("a.txt", f"token {FAKE_GH}\n", "first")
        self.commit("b.txt", f"again {FAKE_GH}\n", "second")
        (finding,) = self.scan()
        self.assertEqual(finding["first_commit"], first)
        self.assertEqual(sorted(finding["paths"]), ["a.txt", "b.txt"])
        self.assertTrue(finding["in_head"])

    def test_introducer_found_even_when_a_descendant_has_an_earlier_date(self):
        self.commit("readme.md", "hello\n", "init")
        introducer = self.commit("a.txt", f"{FAKE_AWS}\n", "introduce",
                                 env={"GIT_COMMITTER_DATE": "2030-01-01T00:00:00Z"})
        self.commit("b.txt", f"{FAKE_AWS}\n", "copy, clock behind",
                    env={"GIT_COMMITTER_DATE": "2001-01-01T00:00:00Z"})
        (finding,) = self.scan()
        self.assertEqual(finding["first_commit"], introducer)

    def test_scans_other_branches(self):
        self.commit("readme.md", "hello\n", "init")
        git(self.repo, "checkout", "-q", "-b", "feature")
        self.commit("key.pem", key_file("Ab"), "add key")
        git(self.repo, "checkout", "-q", "main")
        self.assertEqual(self.rules(), ["private-key"])

    def test_reflog_finds_a_commit_no_ref_reaches(self):
        self.commit("readme.md", "hello\n", "init")
        self.commit("k.txt", f"{FAKE_AWS}\n", "oops")
        git(self.repo, "reset", "-q", "--hard", "HEAD~1")
        self.assertEqual(self.scan(), [])
        self.assertEqual(self.rules(reflog=True), ["aws-access-token"])

    def test_same_secret_twice_in_one_file_is_listed_once(self):
        self.commit("a.txt", f"{FAKE_AWS}\n{FAKE_AWS}\n", "twice")
        (finding,) = self.scan()
        self.assertEqual(finding["paths"], ["a.txt"])

    # --- review regressions -----------------------------------------------------------

    def test_distinct_private_keys_get_distinct_fingerprints(self):
        self.commit("test/fixture.pem", key_file("Ab"), "fixture")
        self.commit("deploy/prod.pem", key_file("Zq"), "prod")
        findings = self.scan()
        self.assertEqual(len(findings), 2)
        fixture = next(f for f in findings if f["paths"] == ["test/fixture.pem"])
        remaining = self.scan(allowed=frozenset({fixture["fingerprint"]}))
        self.assertEqual([f["paths"] for f in remaining], [["deploy/prod.pem"]])
        self.assertTrue(fixture["masked"].startswith("[RSA PRIVATE KEY block, "))

    def test_header_plus_blank_line_blocks_do_not_share_a_fingerprint(self):
        self.commit("a.pem", f"{BEGIN}\n\n", "header and blank")
        self.commit("b.pem", f"{BEGIN}\n\n", "another")
        self.assertEqual(self.rules(), ["private-key", "private-key"])

    def test_pgp_private_key_block(self):
        self.commit("k.asc", f"{PGP_BEGIN}\nlQOYBF\n-----END PGP PRIVATE KEY BLOCK-----\n", "pgp")
        self.assertEqual(self.rules(), ["private-key"])

    def test_secret_added_in_a_merge_resolution(self):
        self.commit("a.txt", "base\n", "base")
        git(self.repo, "checkout", "-q", "-b", "side")
        self.commit("a.txt", "side\n", "side")
        git(self.repo, "checkout", "-q", "main")
        self.commit("a.txt", "main\n", "main")
        subprocess.run(["git", "-C", str(self.repo), "merge", "-q", "side"], capture_output=True)
        (self.repo / "a.txt").write_text("resolved\n")
        (self.repo / "creds.txt").write_text(f"{FAKE_AWS}\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--no-edit")
        self.assertEqual(self.rules(), ["aws-access-token"])

    def test_quoted_and_spaced_paths(self):
        self.commit("café.txt", f"{FAKE_AWS}\n", "accent")
        self.commit('q"x.txt', f"{FAKE_GH}\n", "quote")
        self.commit("x y.txt", f"{FAKE_AWS_2}\n", "space")
        found = {f["paths"][0]: f for f in self.scan()}
        self.assertEqual(set(found), {"café.txt", 'q"x.txt', "x y.txt"})
        self.assertTrue(all(f["in_head"] for f in found.values()))

    def test_an_added_line_that_looks_like_a_header_cannot_hide_a_secret(self):
        self.commit("a.txt", f"++ b/evil\n{FAKE_AWS}\n", "sneaky")
        (finding,) = self.scan()
        self.assertEqual(finding["paths"], ["a.txt"])
        self.assertEqual(finding["line"], 2)

    def test_generic_assignment_forms(self):
        lines = [f'db_password = "{FAKE_GENERIC}"', f'CLIENT_SECRET="{FAKE_GENERIC}x"',
                 f'"password": "{FAKE_GENERIC}y"', f"password: {FAKE_GENERIC}z",
                 f"aws_secret_access_key = {FAKE_GENERIC}w"]
        self.commit("s.txt", "\n".join(lines) + "\n", "forms")
        findings = self.scan()
        self.assertEqual([f["rule"] for f in findings], ["generic-secret-assignment"] * 5)
        self.assertTrue(all(f["masked"].startswith("…(") for f in findings))

    def test_generic_assignment_ignores_placeholders_and_low_entropy(self):
        self.commit("s.py", 'password = "changeme-please-123"\napi_key = "aaaaaaaaaaaaaaaa"\n'
                    'token = "${GITHUB_TOKEN_VALUE}"\n', "placeholders")
        self.assertEqual(self.scan(), [])

    def test_a_key_matching_two_rules_is_reported_once(self):
        anthropic = "sk-ant-" + "api03-" + "Q9x" * 14
        self.commit("a.txt", f"key {anthropic}\n", "anthropic")
        self.assertEqual(self.rules(), ["anthropic-api-key"])

    def test_a_token_inside_a_generic_value_is_reported_as_the_token_only(self):
        self.commit("a.env", f"secret=xx-{FAKE_GH}\n", "embedded")
        self.assertEqual(self.rules(), ["github-token"])

    def test_long_unbroken_lines_scan_in_linear_time(self):
        # A hex blob or minified line: the old name pattern was quadratic (100 KB took minutes).
        import time
        for line in ["6080" * 25_000, "token" * 20_000, "_pin_" * 20_000]:
            start = time.monotonic()
            self.assertEqual(list(scan_history.find_in_line(line)), [])
            scan_history.mask_line(line, True)
            self.assertLess(time.monotonic() - start, 5)

    def test_an_assignment_inside_a_url_value_is_found(self):
        self.commit("a.cfg", f"callback=https://example.invalid/cb?access_token={FAKE_GENERIC}\n", "url")
        self.assertEqual(self.rules(), ["generic-secret-assignment"])

    def test_file_without_a_trailing_newline(self):
        self.commit("a.txt", f"{FAKE_AWS}", "no newline")
        self.commit("a.txt", f"{FAKE_AWS}\n{FAKE_AWS_2}", "still no newline")
        self.assertEqual(self.rules(), ["aws-access-token", "aws-access-token"])

    # --- how git's output is read --------------------------------------------------------

    def commit_bytes(self, path, data, message="bytes"):
        (self.repo / path).write_bytes(data)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)

    def test_a_secret_after_a_carriage_return_is_found(self):
        self.commit_bytes("log.txt", b"start\nprogress 10%\rkey=" + FAKE_AWS.encode() + b"\n")
        (finding,) = self.scan()
        self.assertEqual((finding["rule"], finding["line"], finding["in_head"]), ("aws-access-token", 2, True))
        _, out, _ = self.run_main(str(self.repo), "--context", f"{finding['first_commit']}:log.txt:2", "--radius", "0")
        self.assertIn("2 | progress 10%␍key=AKIA…(20 chars)", out)

    def test_a_sign_after_a_carriage_return_does_not_upset_the_hunk(self):
        self.commit_bytes("log.txt", b"x\r+y\nkey=" + FAKE_AWS.encode() + b"\n")
        self.assertEqual([(f["rule"], f["line"]) for f in self.scan()], [("aws-access-token", 2)])

    def test_a_carriage_return_does_not_move_later_secrets_to_another_commit(self):
        self.commit_bytes("log.txt", b"x\r-----\nz\n")
        second = self.commit("cfg.env", f"key={FAKE_AWS}\n", "second")
        (finding,) = self.scan()
        self.assertEqual((finding["first_commit"], finding["paths"], finding["line"], finding["in_head"]),
                         (second, ["cfg.env"], 1, True))

    def test_a_private_key_with_crlf_line_endings_is_found_in_head(self):
        self.commit_bytes("k.pem", key_file("Ab").replace("\n", "\r\n").encode())
        self.assertEqual([(f["rule"], f["in_head"]) for f in self.scan()], [("private-key", True)])

    def test_the_users_git_config_does_not_change_the_result(self):
        ran = Path(self.tmp.name) / "textconv-ran"
        converter = Path(self.tmp.name) / "convert.sh"
        converter.write_text(f'#!/bin/sh\ntouch "{ran}"\necho nothing\n')
        converter.chmod(0o700)
        self.commit(".gitattributes", "*.conv diff=conv\n", "attributes")
        self.commit("b/a.conv", f"one\n{FAKE_AWS}\ntwo\nthree\n{FAKE_GH}\n", "secrets")
        expected = self.scan()
        self.assertEqual([(f["paths"], f["in_head"]) for f in expected], [(["b/a.conv"], True)] * 2)
        for name, value in [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.dstPrefix", "zz/"),
                            ("diff.interHunkContext", "9"), ("diff.conv.textconv", str(converter)),
                            ("diff.external", "/bin/true"), ("diff.relative", "true"), ("color.ui", "always"),
                            ("color.diff", "always")]:
            with self.subTest(config=name):
                git(self.repo, "config", name, value)
                self.assertEqual(self.scan(), expected)
                self.run_main(str(self.repo), "--context", "HEAD:b/a.conv:1")
                git(self.repo, "config", "--unset", name)
        self.assertFalse(ran.exists())

    def test_a_scan_started_in_a_subfolder_reads_the_whole_history(self):
        self.commit("root.env", f"key={FAKE_AWS}\n", "root")
        self.commit("sub/a.txt", "x\n", "sub")
        git(self.repo, "config", "diff.relative", "true")
        code, out, _ = self.run_main(str(self.repo / "sub"))
        self.assertEqual((code, [f["paths"] for f in json.loads(out)]), (1, [["root.env"]]))

    def test_no_text_conversion_can_run_on_a_shown_file(self):
        # `git show` converts a blob only on request today, so the flag itself is checked.
        done = subprocess.CompletedProcess([], 0, "x\n", "")
        with mock.patch.object(scan_history, "git", return_value=done) as called:
            scan_history.in_head(self.repo, "a.txt", "x")
            scan_history.context(self.repo, "HEAD:a.txt:1", 0)
        self.assertEqual([c.args[1:3] for c in called.call_args_list], [("show", "--no-textconv")] * 2)

    def test_hunks_stay_apart_whatever_the_config(self):
        self.commit("a.txt", "1\n2\n3\n4\n5\n", "base")
        git(self.repo, "config", "diff.interHunkContext", "9")
        self.commit("a.txt", f"1\n{FAKE_AWS}\n3\n{FAKE_GH}\n5\n", "two hunks")
        self.assertEqual(sorted(f["line"] for f in self.scan()), [2, 4])

    def test_the_first_commit_is_read_whatever_the_config(self):
        self.commit("a.txt", f"{FAKE_AWS}\n", "root")
        git(self.repo, "config", "log.showRoot", "false")
        self.assertEqual(self.rules(), ["aws-access-token"])

    def test_no_external_diff_command_can_run(self):
        # `git log` runs one only on request today, so the flag itself is checked.
        done = subprocess.CompletedProcess([], 0, "tree\n", "")
        with mock.patch.object(scan_history, "git", return_value=done), \
                mock.patch.object(scan_history.subprocess, "Popen", side_effect=OSError("stop")) as popen:
            with self.assertRaises(scan_history.ScanError):
                list(scan_history.added_lines(self.repo, reflog=False))
        self.assertIn("--no-ext-diff", popen.call_args.args[0])

    # --- history that isn't read ----------------------------------------------------------

    def test_a_shallow_clone_is_an_error(self):
        self.commit("a.env", f"key={FAKE_AWS}\n", "leak")
        self.commit("a.env", "key=\n", "remove")
        shallow = Path(self.tmp.name) / "shallow"
        subprocess.run(["git", "clone", "-q", "--depth", "1", self.repo.as_uri(), str(shallow)],
                       check=True, capture_output=True)
        code, out, err = self.run_main(str(shallow))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("shallow clone", err)
        self.assertEqual(self.run_main(str(self.repo))[0], 1)

    def test_files_git_treats_as_binary_are_named(self):
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "attributes").write_text("*.env -diff\n")
        self.commit("a.env", f"key={FAKE_AWS}\n", "marked")
        self.commit_bytes("wide.txt", f"key={FAKE_AWS}\n".encode("utf-16"))
        self.commit_bytes(f"{FAKE_GH}.bin", b"\0")  # a file name can hold a secret too
        git(self.repo, "rm", "-q", "wide.txt")
        git(self.repo, "commit", "-q", "-m", "a deletion adds nothing")
        code, out, err = self.run_main(str(self.repo))
        self.assertEqual((code, out.strip()), (0, "[]"))
        self.assertIn("note: 3 file(s) not scanned", err)
        self.assertIn("a.env, ghp_…(40 chars).bin, wide.txt", err)
        self.assertNotIn(FAKE_GH, err)

    def test_attributes_of_the_repository_or_the_user_hide_no_file(self):
        user = Path(self.tmp.name) / "attributes"
        user.write_text("*.py -diff\n")
        git(self.repo, "config", "core.attributesFile", str(user))
        git(self.repo, "config", "core.bigFileThreshold", "10")
        self.commit(".gitattributes", "*.env -diff\n*.txt binary\n*.cfg diff=x\n", "attributes")
        git(self.repo, "config", "diff.x.binary", "true")
        for name, value in (("a.env", FAKE_AWS), ("b.txt", FAKE_GH), ("c.cfg", FAKE_GENERIC), ("d.py", FAKE_AWS + "A")):
            self.commit(name, f'password = "{value}"\n', name)
        code, out, err = self.run_main(str(self.repo))
        self.assertEqual(sorted(path for f in json.loads(out) for path in f["paths"]),
                         ["a.env", "b.txt", "c.cfg", "d.py"])
        self.assertNotIn("not scanned", err)

    def test_a_long_list_of_binary_files_is_cut_but_counted(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            scan_history.report_binary([f"{n:03}.png" for n in range(60)] * 2)
            scan_history.report_binary([])
        self.assertIn("60 file(s)", err.getvalue())
        self.assertIn("049.png and 10 more", err.getvalue())
        self.assertNotIn("050.png", err.getvalue())

    def test_a_key_block_ends_at_the_line_limit(self):
        body = ["Ab3x" * 16] * (scan_history.KEY_MAX_LINES + 50)
        self.commit("k.txt", "\n".join([BEGIN, *body]) + "\n", "no end line")
        (finding,) = self.scan()
        kept = len("\n".join([BEGIN, *body[:scan_history.KEY_MAX_LINES - 1]]))
        self.assertEqual(finding["masked"], f"[RSA PRIVATE KEY block, {kept} chars]")

    # --- assignment forms -------------------------------------------------------------------

    TYPED = ["const apiKey: string = {}", "apiKey?: string | undefined = {}", "password: str = {}",
             "password: Optional[str] = {}", "val secret: String = {}", "let password: String? = {}",
             "const API_KEY: &'static str = {}"]
    ARROWS = ["password := {}", "'password' => {}", ":password => {}"]
    COMPOUND = ["password += {}", "password ||= {}", "password ??= {}", "password &&= {}", "$password .= {}", "password ?= {}"]
    DECLARED = ["var password string = {}", "const password string = {}", "password varchar(20) := {}",
                "char password[] = {}", "char password[MAX_LEN] = {}", 'config["password"] = {}',
                "$config['db']['password'] = {}"]
    COMPARED = ["if password == {}:", "if (password === {}) {{", "password != {}"]

    def test_assignment_forms_of_other_languages(self):
        for form in self.TYPED + self.ARROWS + self.COMPARED + self.COMPOUND + self.DECLARED:
            for quote in "\"'":
                line = form.format(quote + FAKE_GENERIC + quote)
                with self.subTest(line=form, quote=quote):
                    self.assertEqual(list(scan_history.find_in_line(line)),
                                     [("generic-secret-assignment", FAKE_GENERIC)])
        for line in (f"PASSWORD := {FAKE_GENERIC}", f"var password string = `{FAKE_GENERIC}`"):
            self.assertEqual(len(list(scan_history.find_in_line(line))), 1)

    def test_string_forms_of_other_languages(self):
        for form in ['password = """{}"""', "password = \'\'\'{}\'\'\'", 'password = b"{}"', 'password = @"{}"',
                     'var password string = """{}"""', 'password: str = """{}"""']:
            with self.subTest(form=form):
                self.assertEqual(list(scan_history.find_in_line(form.format(FAKE_GENERIC))),
                                 [("generic-secret-assignment", FAKE_GENERIC)])

    def test_a_yaml_value_is_not_taken_for_a_type(self):
        value = "Zt9qL2vXw8rP4kM7QbTn5s"
        for line in [f"secret: {value}=", f"secret: {value}==", f'secret: {value} # was = "x"']:
            with self.subTest(line=line):
                (found,) = scan_history.find_in_line(line)
                self.assertTrue(found[1].startswith(value))

    def test_variables_and_words_after_the_new_operators_are_not_secrets(self):
        for line in ["if token == expected_token_value:", "token => setAccessTokenValue", "secret := loadSecretFromVault",
                     'if (token.kind === "JSXOpeningElement") {', "cancellationToken?: CancellationToken): void",
                     "'password' => 'required|string|min:8',", "'token' => 'services.mail-gun.token'",
                     'data["token"] = generateBackupKeyFromVault', "token[i] = generateBackupKeyFromVault", 'token += "&redirect_uri=/home"',
                     '<input password class="btn-primary-xl_quick wide">', "var tokenizer string = " + f'"{FAKE_GENERIC}"']:
            with self.subTest(line=line):
                self.assertEqual(list(scan_history.find_in_line(line)), [])

    def test_mask_line_hides_a_weak_password_in_every_form(self):
        for form in self.TYPED + self.ARROWS + self.COMPARED + self.COMPOUND + self.DECLARED:
            for finding_line in (False, True):
                with self.subTest(form=form, finding_line=finding_line):
                    masked = scan_history.mask_line(form.format('"letmein"'), finding_line)
                    self.assertNotIn("letmein", masked)
        for line in ['password = os.environ.get("DB_PASSWORD", "letmein")', 'const password = process.env.PW || "letmein";',
                     "const password = process.env.PW || `letmein`;", 'password = """letmein"""', 'password = b"letmein"',
                     'connect("", "letmein", password)', "it's the password \"letmein\"", 'f(password, "let\\"letmein")',
                     "password: open letmein", "PASSWORD=ab,letmein", "<password>letmein</password>",
                     "// don't use 'letmein', it's the password", "path('\\', 'letmein', password)",
                     'x = {"a": "letmein", "password": "b"}', "<password>letmein", "<password><![CDATA[letmein]]></password>", "<b>pw</b> letmein<br>",
                     'password = "letmein', 'password, x = "a", "letmein"',
                     'db_pw = "letmein"', 'getenv("SECRET") ?: "letmein"']:
            for finding_line in (False, True):
                with self.subTest(line=line, finding_line=finding_line):
                    self.assertNotIn("letmein", scan_history.mask_line(line, finding_line))
        self.assertNotIn("abc", scan_history.mask_line('login("", "abc")', True))  # any length on the finding's line
        self.assertEqual(scan_history.mask_line('label = "" + "service"'), 'label = "" + "service"')
        for line in ['connect("db", "Letmein")', "connect(`letmein1`)", 'x = f("db", "Letmein', 'it\'s "Letmein"']:
            with self.subTest(line=line):
                self.assertNotIn("etmein", scan_history.mask_line(line))
        self.assertEqual(scan_history.mask_line('  "password": "letmein",'), '  "password": …(9 chars),')
        self.assertIn("password: str = …(9 chars)", scan_history.mask_line('password: str = "letmein"'))

    def test_mask_line_hides_url_passwords(self):
        for url, password in [("redis://:hunter2@cache:6379", "hunter2"), ("postgres://app:s3cr/et@db/main", "s3cr/et"),
                              ("https://x:" + "aB3" * 200 + "@host/", "aB3aB3")]:
            for finding_line in (False, True):
                with self.subTest(url=url[:30], finding_line=finding_line):
                    masked = scan_history.mask_line(f"url {url}", finding_line)
                    self.assertNotIn(password, masked)
                    self.assertNotIn("/et@", masked)

    def test_the_new_patterns_are_linear(self):
        # Growth in CPU time (a busy machine changes wall-clock time): four times the input is about 4x the
        # time when linear, 16x when quadratic.
        import time

        def cost(unit, n):
            best = float("inf")
            for _ in range(3):
                start = time.process_time()
                scan_history.mask_line(unit * n, True)
                scan_history.mask_line(unit * n)
                best = min(best, time.process_time() - start)
            return best

        for unit in ["token: a", "token: a<", "token:a|", "://a:", "://:", "token=", "token?", "token :=", "=", "?:",
                     "token a ", "token[", "token[a", "token['", "\"\\", "`a", "<a>b", "pw '", "token||"]:
            with self.subTest(unit=unit):
                self.assertLess(cost(unit, 16_000), 8 * cost(unit, 4_000) + 0.05)

    def test_unterminated_key_blocks_are_still_reported(self):
        (self.repo / "half.pem").write_text(f"{BEGIN}\nMIIEowAbAbAb\n")
        (self.repo / "z.txt").write_text(f"{FAKE_AWS}\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "key cut short, then another file")
        self.commit("last.pem", f"{BEGIN}\nMIIEowZqZqZq\n", "key cut short at the end")
        self.assertEqual(sorted(self.rules()), ["aws-access-token", "private-key", "private-key"])

    def test_one_line_key_is_masked_and_other_secrets_on_the_hunk_still_found(self):
        body = "MIIEow" + "Kq7Zp3" * 10
        one_line = BEGIN + "\\n" + body + "\\n" + END
        token = "Zt9qL2vXw8rP4kM7" + "aQ"
        self.commit("sa.json", '{\n  "private_key": "' + one_line + '",\n  "token": "' + token + '"\n}\n', "gcp")
        findings = self.scan()
        self.assertEqual(sorted(f["rule"] for f in findings), ["generic-secret-assignment", "private-key"])
        dumped = json.dumps(findings)
        self.assertNotIn(body, dumped)
        self.assertNotIn(token, dumped)

    def test_a_key_header_in_prose_does_not_swallow_the_hunk(self):
        self.commit("README.md", f"Never commit a {BEGIN} file.\nExample: see docs.\nkey {FAKE_AWS}\n", "docs")
        self.assertIn("aws-access-token", self.rules())

    def test_lines_after_a_stray_key_header_are_still_scanned(self):
        self.commit("notes.txt", f"Format: {BEGIN}\n{FAKE_AWS}\n", "bare key after header")
        self.commit("c.yml", f"note: {BEGIN}\npassword: {FAKE_GENERIC}\n", "yaml after header")
        self.assertEqual(sorted(self.rules()), ["aws-access-token", "generic-secret-assignment",
                                                "private-key", "private-key"])

    def test_non_ascii_names_with_quotes(self):
        self.commit('é"x.txt', f"{FAKE_AWS}\n", "latin")
        self.commit('日"x.txt', f"{FAKE_GH}\n", "cjk")
        found = {f["paths"][0]: f["in_head"] for f in self.scan()}
        self.assertEqual(found, {'é"x.txt': True, '日"x.txt': True})

    def test_a_malformed_quoted_path_is_kept_rather_than_aborting(self):
        self.assertEqual(scan_history.unquote_path('"b/bad\\x"'), "bad\\x")
        self.assertEqual(scan_history.unquote_path("b/x y.txt\t"), "x y.txt")

    def test_code_is_not_reported_as_a_secret(self):
        lines = ["token = self._extract_bearer_token(request)",
                 "password_hash = hashlib.sha256(raw).hexdigest()",
                 "apiKey: process.env.ANTHROPIC_API_KEY_VALUE",
                 "tokenizer = AutoTokenizer.from_pretrained(name_or_path)",
                 "max_tokens=self.config.maxTokensValue",
                 "pwd = Path.cwd().resolve().parent",
                 "self._tokens = min(self._capacity, refill)"]
        self.commit("code.py", "\n".join(lines) + "\n", "code")
        self.assertEqual(self.scan(), [])

    def test_current_token_formats(self):
        r = "Q9x7Kp2M"  # mixed case and digits, as real keys are
        samples = {
            "github-fine-grained-pat": "github_" + "pat_" + "11ABCDE" + r * 8,
            "gitlab-pat": "gl" + "pat-" + r * 3,
            "anthropic-api-key": "sk-" + "ant-admin01-" + r * 4,
            "openai-api-key": "sk-" + "svcacct-" + r * 6,
            "slack-app-token": "xa" + "pp-1-A0B1C2D3E4-1234567890123-" + "a1b2c3d4" * 4,
            "slack-webhook-url": "hooks.slack.com/" + "services/" + "T0A1B2C3D/B4E5F6G7H/" + "a1B2c3D4e5F6g7H8i9J0k1L2",
            "stripe-access-token": "sk_" + "test_" + r * 3,
            "npm-access-token": "np" + "m_" + "a1B2c3D4e5" * 3 + "f6G7h8",
            "pypi-upload-token": "pypi-" + "AgEIcHlwaS5vcmc" + r * 7,
            "huggingface-access-token": "hf_" + "aBcDeFgHiJ" * 3 + "kLmN",
            "sendgrid-api-token": "SG." + "a1B2c3D4e5F6g7H8i9J0k1" + "." + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0u1V",
            "aws-access-token": "AS" + "IA" + "Q7XK2M4PZ8RT1VWC",
        }
        for rule, value in samples.items():
            with self.subTest(rule=rule):
                self.assertEqual([r for r, _ in scan_history.find_in_line(f"x = {value} ")], [rule])

    def test_loose_shapes_need_a_random_looking_value(self):
        for text in ["class sk-this-is-a-long-css-class-name-for-buttons", "hf" + "_" + "abcdefghijklmnopq" * 2]:
            with self.subTest(text=text):
                self.assertEqual(list(scan_history.find_in_line(text)), [])

    def test_short_values_show_no_prefix(self):
        self.assertEqual(scan_history.mask("slack-token", "xoxb-12345678"), "…(13 chars)")

    # --- context ----------------------------------------------------------------------

    def test_context_masks_secrets_and_key_material(self):
        sha = self.commit("a.txt", f"one\nkey = {FAKE_AWS}\n{key_file('Ab')}after\n", "ctx")
        code, out, _ = self.run_main(str(self.repo), "--context", f"{sha}:a.txt:2", "--radius", "4")
        self.assertEqual(code, 0)
        self.assertNotIn(FAKE_AWS, out)
        self.assertNotIn("MIIEow", out)
        self.assertIn("AKIA…(20 chars)", out)
        self.assertIn("[private key material]", out)

    def test_context_masks_what_the_scanner_does_not_report(self):
        weak, url_pw = "hunter2hunter2", "s3cr3tP4ss"
        sha = self.commit("db.py", f'password = "{weak}"\nurl = "postgres://app:{url_pw}@db/main"\nname = "service"\n', "db")
        code, out, _ = self.run_main(str(self.repo), "--context", f"{sha}:db.py:2")
        self.assertEqual(code, 0)
        self.assertNotIn(weak, out)
        self.assertNotIn(url_pw, out)
        self.assertIn("service", out)

    def test_context_masks_short_and_spaced_passwords(self):
        lines = ['password = "hunter2"', 'DB_PASSWORD: "Summer2024"', '"password": "letmein!"',
                 'secret: "my secret phrase"', 'conn = connect("db", "admin", "P@ss!w0rd#123")',
                 'passphrase = "correct horse battery"', 'pass: hunter2', 'pin: 1234',
                 'label = "service"']
        sha = self.commit("c.py", "\n".join(lines) + "\n", "short")
        code, out, _ = self.run_main(str(self.repo), "--context", f"{sha}:c.py:3", "--radius", "8")
        self.assertEqual(code, 0)
        for value in ["hunter2", "Summer2024", "letmein!", "my secret phrase", "P@ss!w0rd#123",
                      "correct horse battery", "1234"]:
            self.assertNotIn(value, out)
        self.assertIn('"service"', out)

    def test_context_errors(self):
        self.commit("a.txt", "x\n", "init")
        self.assertEqual(self.run_main(str(self.repo), "--context", "nonsense")[0], 2)
        self.assertEqual(self.run_main(str(self.repo), "--context", "HEAD:missing.txt:1")[0], 2)

    def test_context_spec_is_never_read_as_a_git_option(self):
        self.commit("a.txt", "x\n", "init")
        target = Path(self.tmp.name) / "written-by-git"
        code, _, _ = self.run_main(str(self.repo), f"--context=--output={target}:a.txt:1")
        self.assertEqual(code, 2)
        self.assertFalse(target.exists())

    # --- CLI and errors -----------------------------------------------------------------

    def test_main_writes_json_reads_an_allow_file_and_creates_a_private_key_file(self):
        self.commit("a.txt", f"{FAKE_AWS}\n{FAKE_GH}\n", "add")
        out = Path(self.tmp.name) / "out.json"
        code, _, _ = self.run_main(str(self.repo), "--out", str(out))
        self.assertEqual(code, 1)
        self.assertEqual(self.key_path.stat().st_mode & 0o777, 0o600)
        gh = next(f for f in json.loads(out.read_text()) if f["rule"] == "github-token")
        allow = Path(self.tmp.name) / "allow.txt"
        allow.write_text(f"# reviewed\n{gh['fingerprint']}  # test token\n\n")
        code, _, _ = self.run_main(str(self.repo), "--allow", str(allow), "--out", str(out))
        self.assertEqual([f["rule"] for f in json.loads(out.read_text())], ["aws-access-token"])
        self.assertNotIn(FAKE_AWS, out.read_text())

    def test_key_file_is_tightened_validated_and_never_tracked(self):
        self.commit("a.txt", "x\n", "init")
        self.key_path.write_text("ab" * 32)
        os.chmod(self.key_path, self.key_path.stat().st_mode | 0o040)  # group-readable
        code, out, err = self.run_main(str(self.repo))
        self.assertEqual(code, 0)
        self.assertEqual(self.key_path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("ab" * 32, out + err)
        for bad in ["", "not hex", "ab" * 8]:
            with self.subTest(bad=bad):
                self.key_path.write_text(bad)
                code, out, err = self.run_main(str(self.repo))
                self.assertEqual(code, 2)
                self.assertIn("not a valid key", err)
        tracked = self.repo / "scan.key"
        tracked.write_text("cd" * 32)
        git(self.repo, "add", "scan.key")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scan_history.main([str(self.repo), "--key-file", str(tracked)])
        self.assertEqual(code, 2)
        self.assertIn("tracked by git", err.getvalue())
        self.assertNotIn("cd" * 32, out.getvalue() + err.getvalue())

    def test_main_on_a_clean_history_returns_zero(self):
        self.commit("a.txt", "nothing secret here\n", "init")
        self.assertEqual(self.run_main(str(self.repo))[0], 0)

    def test_errors_exit_2(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(self.run_main(other)[0], 2)
        self.commit("a.txt", "x\n", "init")
        self.assertEqual(self.run_main(str(self.repo), "--allow", "/no/such/file")[0], 2)

    def test_a_failing_git_log_is_an_error_not_a_clean_result(self):
        self.commit("a.txt", "x\n", "init")
        with self.assertRaises(scan_history.ScanError):
            list(scan_history.added_lines(self.repo / "missing-subdir", reflog=False))
        real = scan_history.added_lines

        def failing(repo, reflog, binary):
            raise scan_history.ScanError("git log failed")
            yield  # pragma: no cover

        scan_history.added_lines = failing
        try:
            self.assertEqual(self.run_main(str(self.repo))[0], 2)
        finally:
            scan_history.added_lines = real

    def test_git_missing_is_an_error(self):
        real = scan_history.subprocess.run

        def no_git(*a, **k):
            raise FileNotFoundError("git")

        scan_history.subprocess.run = no_git
        try:
            self.assertEqual(self.run_main(str(self.repo))[0], 2)
        finally:
            scan_history.subprocess.run = real
        real_popen = scan_history.subprocess.Popen
        scan_history.subprocess.Popen = no_git
        try:
            with self.assertRaises(scan_history.ScanError):
                list(scan_history.added_lines(self.repo, reflog=False))
        finally:
            scan_history.subprocess.Popen = real_popen

    def test_a_hung_git_call_is_an_error(self):
        real = scan_history.subprocess.run
        seen = {}

        def hang(*a, **k):
            seen["timeout"] = k.get("timeout")
            raise subprocess.TimeoutExpired(a[0], k.get("timeout"))

        scan_history.subprocess.run = hang
        try:
            code, _, err = self.run_main(str(self.repo))
        finally:
            scan_history.subprocess.run = real
        self.assertEqual(code, 2)
        self.assertEqual(seen["timeout"], scan_history.GIT_TIMEOUT_S)
        self.assertIn("timed out", err)

    def test_cli_exit_codes_and_output(self):
        script = Path(scan_history.__file__)
        cmd = [sys.executable, "-I", str(script), str(self.repo), "--key-file", str(self.key_path)]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.commit("a.txt", f"{FAKE_AWS}\n", "add")
        found = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(found.returncode, 1)
        self.assertNotIn(FAKE_AWS, found.stdout + found.stderr)


if __name__ == "__main__":
    unittest.main()
