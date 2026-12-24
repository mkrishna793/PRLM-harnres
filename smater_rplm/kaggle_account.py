"""Kaggle CLI account access. Only credentials() mints a short-lived token."""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


class KaggleError(RuntimeError):
    """Redacted account failure safe to include in run diagnostics."""


@dataclass(frozen=True, slots=True)
class Credentials:
    url: str
    key: str = field(repr=False)
    expires_at: float


def _cli(*args, directory, private=False):
    # No inherited model or proxy credentials. The CLI uses its own account.
    allowed = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME",
               "KAGGLE_CONFIG_DIR", "KAGGLE_API_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    try:
        result = subprocess.run(["kaggle", "benchmarks", *args], cwd=directory,
            env=env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if private else subprocess.PIPE,
            text=True, encoding="utf-8", timeout=15)
        if result.returncode == 0:
            return result.stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    raise KaggleError("Kaggle CLI request failed. Check CLI availability and account login.")


def _read(*args):
    with tempfile.TemporaryDirectory(prefix="smater-account-") as directory:
        return _cli(*args, directory=directory)


def quota() -> dict[str,int]:
    """Integer micro-USD. The Kaggle CLI reports a cent-rounded balance."""
    raw = _read("quota", "--format", "json")
    try:
        data = json.loads(raw)
        if not isinstance(data, list) or len(data) != 2:
            raise ValueError
        amounts = {}
        for row in data:
            period = {"Daily":"daily", "Monthly":"monthly"}[row["period"]]
            for k in ("total","remaining","used"):
                price = row[k]
                if not re.fullmatch(r"\$[0-9]{1,12}\.[0-9]{2}", price):
                    raise ValueError
                amounts[f"{period}_{k}"] = int(Decimal(price[1:]) * 1_000_000)
            total = amounts[f"{period}_total"]
            remaining = amounts[f"{period}_remaining"]
            used = amounts[f"{period}_used"]
            if remaining > total or abs(max(0,total-used) - remaining) > 10_000:
                raise ValueError
        if len(amounts) == 6:
            return amounts
    except (KeyError, TypeError, ValueError):
        pass
    raise KaggleError("Missing or invalid Kaggle daily/monthly quota.")


def models() -> dict[str,str]:
    lines = _read("tasks","models").strip().splitlines()
    if (len(lines)<3 or lines[0].split()!=["Slug","Display","Name"]
            or not re.fullmatch("-+", lines[1].strip())):
        raise KaggleError("Kaggle model catalogue unavailable.")
    out = {}
    for line in lines[2:]:
        row = line.split(None,1)
        if (len(row)!=2 or not re.fullmatch(r"[A-Za-z0-9][\w./:-]*",row[0],re.ASCII)
                or row[0] in out or not row[1].isprintable()):
            raise KaggleError("Unexpected Kaggle model catalogue entry.")
        out[row[0]] = row[1].strip()
    return out


def validate_url(url: str) -> str:
    """Only accept a Kaggle proxy origin and ordinary base path from the CLI."""
    if isinstance(url,str) and re.fullmatch(
        r"https://(?:(?:[a-z0-9-]+\.)*kaggle\.com|mp(?:-[a-z0-9-]+)?\.kaggle\.net)"
        r"(?::443)?(?:/[A-Za-z0-9_.-]+)*/?",url
    ) and not {".",".."}.intersection(urlsplit(url).path.split("/")):
        return url.rstrip("/")
    raise KaggleError("Unrecognized Kaggle model proxy endpoint.")


def provider_routes() -> set[str]:
    """Read only LLMS_AVAILABLE from the CLI's disposable local setup."""
    with tempfile.TemporaryDirectory(prefix="smater-routes-") as directory:
        target=Path(directory)/"catalog.env"
        _cli("init","-y","--env-file",str(target),"--example-file",str(Path(directory)/"example.py"),
             directory=directory,private=True)
        if target.is_file() and not target.is_symlink() and target.stat().st_size<=65536:
            for line in target.read_text().splitlines():
                if line.startswith("LLMS_AVAILABLE="):
                    routes={s.strip() for s in line.partition("=")[2].strip().strip("\"'").split(",")}
                    return {r for r in routes if re.fullmatch(r"[\w.-]+/[\w.@:-]+",r)}
    raise KaggleError("No local provider routes supplied by Kaggle.")


def credentials() -> Credentials:
    """No shell sourcing or ambient .env. Delete private temporary files on exit."""
    try:
        with tempfile.TemporaryDirectory(prefix="smater-kaggle-") as directory:
            target = Path(directory)/"account.env"
            _cli("auth", "-y", "--env-file", str(target), directory=directory, private=True)
            if not target.is_file() or target.is_symlink() or target.stat().st_size>65536:
                raise ValueError
            fields = {}
            for line in target.read_text(encoding="utf8").splitlines():
                if not line.strip():
                    continue
                name, sep, value = line.partition("=")
                if not sep or name in fields:
                    raise ValueError
                fields[name] = value
            if set(fields)!={"MODEL_PROXY_URL","MODEL_PROXY_API_KEY","MODEL_PROXY_EXPIRY_TIME"}:
                raise ValueError
            base = validate_url(fields["MODEL_PROXY_URL"])
            key = fields["MODEL_PROXY_API_KEY"]
            expiry = datetime.fromisoformat(fields["MODEL_PROXY_EXPIRY_TIME"])
            if (not re.fullmatch(r"[!-~]+",key) or not expiry.tzinfo or
                    expiry.timestamp() <= time.time()+60):
                raise ValueError
            return Credentials(base,key,expiry.timestamp())
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        pass
    raise KaggleError("Invalid or expired Kaggle proxy credentials.")
