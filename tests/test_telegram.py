"""scripts/send_telegram.py offline: urlopen is mocked, nothing is sent."""
import importlib.util
import json
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("send_telegram", ROOT / "scripts" / "send_telegram.py")
tg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tg)

TOKEN = "123456:SECRET-TOKEN"


def camp(code, verdict, ex="binance", **kw):
    base = {"code": code, "exchange": ex, "title": f"Campaign {code}", "url": f"https://x/{code}",
            "verdict": verdict, "steps": ["Open the page", "Answer the quiz"], "reward": "10 USDT",
            "deadline_utc": "2026-12-07 00:00", "reason": "r"}
    base.update(kw)
    return base


def brief(tmp_path, data, name="2026-12-01.json"):
    (tmp_path / name).write_text(json.dumps(data))
    return {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "42", "SCOUT_BRIEFS_DIR": str(tmp_path),
            "SCOUT_DATE": "2026-12-01"}


class Resp:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    def __init__(self, payload=None, exc=None):
        self.payload, self.exc, self.reqs = payload or {"ok": True}, exc, []

    def __call__(self, req, timeout=None):
        self.reqs.append(req)
        if self.exc:
            raise self.exc
        return Resp(self.payload)

    def texts(self):
        return [urllib.parse.parse_qs(r.data.decode())["text"][0] for r in self.reqs]


DATA = {"summary": "s", "provider": "near-ai:openai/gpt-4.1-mini",
        "campaigns": [camp("a" * 32, "DO_IT"), camp("bitget:1", "MAYBE", "bitget"),
                      camp("okx:x", "SKIP", "okx"), camp("b" * 32, "SKIP")]}


def test_unset_env_skips_silently(tmp_path, capsys):
    op = Opener()
    assert tg.main({}, opener=op) == 0
    assert tg.main({"TELEGRAM_BOT_TOKEN": TOKEN}, opener=op) == 0
    assert op.reqs == [] and capsys.readouterr().out == ""


def test_summary_content_and_request(tmp_path):
    op = Opener()
    assert tg.main(brief(tmp_path, DATA), opener=op) == 0
    req = op.reqs[0]
    assert req.full_url == f"https://api.telegram.org/bot{TOKEN}/sendMessage" and req.get_method() == "POST"
    assert urllib.parse.parse_qs(req.data.decode())["chat_id"] == ["42"]
    text = op.texts()[0]
    assert "Mode: AI via NEAR AI fallback (openai/gpt-4.1-mini)" in text
    assert "Found: Binance 2, Bitget 1, OKX 1 (4 total)" in text
    assert "1. Campaign " + "a" * 32 + " [Binance]" in text
    assert "Do: Open the page; Answer the quiz" in text and "Reward: 10 USDT" in text
    assert "Deadline: 2026-12-07 01:00 WAT" in text and "https://x/" + "a" * 32 in text
    assert "MAYBE (1)" in text and "Skipped: 2" in text


def test_tools_only_mode_and_dry_run_file(tmp_path):
    data = {"summary": "s", "provider": "none (dry-run)", "campaigns": [camp("c" * 32, "MAYBE")],
            "per_exchange": {"binance": 1, "okx": 0}}
    env = brief(tmp_path, data, name="dry-run-2026-12-01.json")
    env["SCOUT_MODE"] = "tools-only-fallback"
    op = Opener()
    tg.main(env, opener=op)
    text = op.texts()[0]
    assert "Mode: tools-only, no AI (AI run failed, fallback brief)" in text and "DO IT: none today." in text
    assert "Found: Binance 1, OKX 0 (1 total)" in text


def test_openrouter_mode_line():
    assert tg.mode_line({"provider": "openrouter:google/gemma-4-31b-it:free"}, "agent", "agent") == \
        "Mode: AI (google/gemma-4-31b-it:free)"


def test_long_brief_is_split_under_4000(tmp_path):
    many = {"summary": "s", "provider": "openrouter:m",
            "campaigns": [camp(f"{i:032d}", "DO_IT", steps=["step " * 40] * 3) for i in range(30)]}
    op = Opener()
    tg.main(brief(tmp_path, many), opener=op)
    texts = op.texts()
    assert len(texts) > 1 and all(len(t) <= 4000 for t in texts)
    assert sum(t.count("[Binance]") for t in texts) == 30
    assert all(len(p) <= 50 for p in tg.split("x" * 120, limit=50))


def test_telegram_error_warns_and_never_fails(tmp_path, capsys):
    op = Opener(exc=OSError(f"connection refused for bot{TOKEN}"))
    assert tg.main(brief(tmp_path, DATA), opener=op) == 0
    out = capsys.readouterr().out
    assert "::warning::Telegram send failed" in out and TOKEN not in out
    op = Opener(payload={"ok": False, "description": "Bad Request: chat not found"})
    assert tg.main(brief(tmp_path, DATA), opener=op) == 0
    assert "chat not found" in capsys.readouterr().out


def test_missing_brief_warns(tmp_path, capsys):
    env = {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "42", "SCOUT_BRIEFS_DIR": str(tmp_path),
           "SCOUT_DATE": "2026-12-01"}
    assert tg.main(env, opener=Opener()) == 0
    assert "no brief JSON" in capsys.readouterr().out


def test_summary_flags_feed_outage():
    summarize = tg.summarize
    text = summarize({"provider": "near-ai:m", "campaigns": [], "feed_outage": True,
                      "feed_errors": ["a", "b"]}, "agent", "2026-12-07", "feeds-outage")
    assert "FEED OUTAGE: no exchange feed could be read (2 error(s))" in text
    text = summarize({"campaigns": [], "feeds_failed": ["kucoin"]}, "agent", "2026-12-07")
    assert "Could not read: KuCoin" in text
