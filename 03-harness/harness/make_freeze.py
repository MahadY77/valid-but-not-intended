"""Freeze step: fingerprints of everything that must not change, and the file to upload to OSF. No AI calls, no cost.
Run: python3 make_freeze.py      (after `python3 prj003.py export-items eval`)
The messages, cards and answer keys are fingerprinted but never put in the upload file."""
import hashlib
import json
import platform
import sys
import zipfile
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL, CODE, SPEC = ROOT / "02-protocol", ROOT / "03-harness" / "harness", ROOT / "03-harness" / "harness-spec"
NEVER_UPLOAD = ("scenario_cards", "items_", "workbook_v1.0", "resolutions", "log.jsonl", "outcomes-")


def stop(msg):
    print("STOPPED: " + msg)
    sys.exit(1)


def main():
    items = ROOT / "04-scenarios" / "items_eval.json"
    if not items.exists():
        stop("run `python3 prj003.py export-items eval` first.")
    n = len(json.loads(items.read_text(encoding="utf-8")))
    if n != 360:
        stop(f"items_eval.json holds {n} messages, not 360.")
    if (PROTOCOL / "OSF-REGISTRATION.txt").exists():
        stop("the study is already registered. Frozen files must not be made again.")
    cards = [SPEC / "scenario_cards_v1.2.json", ROOT / "04-scenarios" / "scenario_cards_v1.2.json"]
    if cards[0].read_bytes() != cards[1].read_bytes():
        stop("the two copies of the scenario cards differ.")
    out = PROTOCOL / "freeze"
    out.mkdir(exist_ok=True)
    now = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC"
    vers = [f"Python {platform.python_version()}  ({platform.platform()})"] + [f"{p}=={version(p)}" for p in ("numpy", "pandas", "scipy", "statsmodels", "openpyxl")]
    (out / "VERSIONS.txt").write_text("\n".join(vers) + "\n", encoding="utf-8")
    docs = sorted(PROTOCOL.glob("PRJ-003-protocol-*.md"))
    code = sorted(CODE.glob("*.py")) + sorted(p for p in SPEC.iterdir() if p.is_file() and p.name[0] != ".")
    private = [items, ROOT / "04-scenarios" / "items_dev.json", ROOT / "04-scenarios" / "PRJ-003_authoring_workbook_v1.0_with_JA_20261211T133900Z.xlsx",
               ROOT / "04-scenarios" / "for-readers" / "returned" / "resolutions.csv", ROOT / "05-results" / "run0" / "log.jsonl"]
    private += sorted((ROOT / "05-results" / "run0").glob("inclusion-*.json"))
    files = docs + code + private + [out / "VERSIONS.txt"]
    lines = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(ROOT).as_posix()}" for f in files]
    (out / "MANIFEST-SHA256.txt").write_text(f"# PRJ-003 frozen files, {now}\n" + "\n".join(lines) + "\n", encoding="utf-8")
    up = [f for f in files if not any(x in f.name for x in NEVER_UPLOAD)] + [out / "MANIFEST-SHA256.txt"]
    with zipfile.ZipFile(out / "OSF-UPLOAD.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in up:
            z.write(f, f.relative_to(ROOT).as_posix())
    print(f"Main-study messages: {n}. Files fingerprinted: {len(files)}. Files in the upload: {len(up)}.")
    print(f"Folder: {out}\nUpload OSF-UPLOAD.zip. Do not change any listed file after this.")


if __name__ == "__main__":
    main()
