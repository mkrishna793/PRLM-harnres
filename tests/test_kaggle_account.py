import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smater_rplm import kaggle_account as account


def fake(output):
    return SimpleNamespace(returncode=0, stdout=output)


@patch("subprocess.run")
class Account(unittest.TestCase):
    def test_quota_currency(self, run):
        daily = dict(period="Daily", total="$10.00", used="$0.00", remaining="$10.00")
        monthly = dict(period="Monthly", total="$100.00", used="$0.08", remaining="$99.92")
        run.return_value = fake(json.dumps([daily, monthly]))
        q = account.quota()
        self.assertEqual(q["monthly_remaining"], 99920000)
        self.assertEqual(q["daily_total"], 10000000)
        self.assertEqual(run.call_args.args[0][-3:], ["quota", "--format", "json"])
        for rows in ([daily], [daily, daily, monthly], [monthly, {**daily, "remaining":"0.00"}],
                     [{**daily,"remaining":"$11.00"}, monthly], [], [daily, {**monthly,"remaining":"$NaN"}]):
            run.return_value = fake(json.dumps(rows))
            with self.assertRaises(account.KaggleError):
                account.quota()

    def test_models(self, run):
        run.return_value = fake("Slug     Display Name\n-------------------\ngpt-oss-120b   GPT OSS 120B\n")
        self.assertEqual(account.models(), {"gpt-oss-120b":"GPT OSS 120B"})
        run.return_value = fake("Invalid key: only-a-fixture")
        with self.assertRaises(account.KaggleError):
            account.models()

    def test_ephemeral_credentials(self, run):
        def auth(args, **kw):
            self.assertEqual(args[1:5], ["benchmarks", "auth", "-y", "--env-file"])
            self.assertEqual(kw["stdout"],subprocess.DEVNULL)
            self.assertEqual(kw["stderr"],subprocess.DEVNULL)
            path=Path(args[-1])
            self.assertEqual(path.parent.stat().st_mode & 0o777,0o700)
            path.write_text("MODEL_PROXY_URL=https://api.kaggle.com/model-proxy/\n"
                            "MODEL_PROXY_API_KEY=only-a-fixture\nMODEL_PROXY_EXPIRY_TIME=2099-01-01T00:00:00Z\n")
            return fake("")
        run.side_effect=auth
        cred=account.credentials()
        self.assertEqual(cred.url, "https://api.kaggle.com/model-proxy")
        self.assertNotIn("only-a-fixture",repr(cred))
        self.assertFalse(Path(run.call_args.args[0][-1]).parent.exists())

    def test_rejects_expired_or_unsafe_endpoint(self,run):
        for url,year in [("https://api.kaggle.com",2001),("https://kaggle.com.example.org",2099),
                         ("https://attacker@api.kaggle.com",2099),("http://api.kaggle.com",2099),
                         ("https://api.kaggle.com?key=value",2099),("https://api.kaggle.com:8080",2099)]:
            def auth(args,**kw):
                Path(args[-1]).write_text(f"MODEL_PROXY_URL={url}\nMODEL_PROXY_API_KEY=only-a-fixture\n"
                                           f"MODEL_PROXY_EXPIRY_TIME={year}-01-01T00:00:00Z\n")
                return fake("")
            run.side_effect=auth
            with self.assertRaises(account.KaggleError) as cm:
                account.credentials()
            self.assertNotIn("only-a-fixture",str(cm.exception))
            self.assertFalse(Path(run.call_args.args[0][-1]).parent.exists())

    def test_cli_error_redaction(self,run):
        run.side_effect=subprocess.TimeoutExpired("only-a-fixture",10)
        with self.assertRaises(account.KaggleError) as cm:
            account.credentials()
        self.assertNotIn("only-a-fixture",str(cm.exception))
    def test_ephemeral_provider_list(self,run):
        def init(args,**kw):
            self.assertIn('init',args)
            path=Path(args[args.index('--env-file')+1])
            path.write_text('LLMS_AVAILABLE=google/gemini-3-flash-preview,openai/gpt-oss-120b\nMODEL_PROXY_API_KEY=test-ignore\n')
            return fake('')
        run.side_effect=init
        self.assertEqual(account.provider_routes(),{'google/gemini-3-flash-preview','openai/gpt-oss-120b'})
        self.assertFalse(Path(run.call_args.kwargs['cwd']).exists())
