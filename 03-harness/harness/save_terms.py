"""D14 rule A3: keep a dated copy of each company's data terms. Run: python3 save_terms.py
Only downloads public web pages. Sends no key, no messages and no study data. Costs nothing."""
import csv
import hashlib
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PAGES = [
    ("anthropic", "https://www.anthropic.com/legal/commercial-terms"),
    ("openai", "https://developers.openai.com/api/docs/guides/your-data"),
    ("google", "https://ai.google.dev/gemini-api/terms"),
    ("alibaba", "https://www.alibabacloud.com/help/en/model-studio/data-retention-policy"),
    ("moonshot", "https://platform.kimi.ai/docs/agreement/modeluse.md"),
    ("deepseek-api-terms", "https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html"),
    ("deepseek-privacy", "https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html"),
    ("openrouter-terms", "https://openrouter.ai/terms"),
    ("openrouter-privacy", "https://openrouter.ai/privacy"),
    ("openrouter-providers", "https://openrouter.ai/docs/guides/privacy/provider-logging"),
]


def main() -> int:
    now = datetime.now(timezone.utc)
    out = Path(__file__).resolve().parents[2] / "05-results" / "verification" / f"provider-terms-{now:%Y%m%dT%H%M%SZ}"
    out.mkdir(parents=True)
    rows, missing = [], []
    for name, url in PAGES:
        file, size, digest, status = "", 0, "", ""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
            with urllib.request.urlopen(req, timeout=40) as r:
                body, status = r.read(), str(r.status)
            file, size, digest = f"{name}.html", len(body), hashlib.sha256(body).hexdigest()
            (out / file).write_bytes(body)
        except Exception as e:
            status = f"{type(e).__name__}: {e}"[:120]
            missing.append(url)
        rows.append([name, url, datetime.now(timezone.utc).isoformat(timespec="seconds"), status, file, size, digest])
        print(f"{'saved ' if file else 'FAILED'}  {name:22s} {size:>8} bytes  {'' if file else status}")
    with open(out / "INDEX.csv", "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([["name", "url", "saved_utc", "status", "file", "bytes", "sha256"]] + rows)
    print(f"\nFolder: {out}")
    for u in missing:
        print(f"Open in Chrome and save as PDF into that folder: {u}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
