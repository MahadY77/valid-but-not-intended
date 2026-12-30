"""Checks this release and repeats the registered analysis from the released answers. Makes no AI calls.
  python3 reproduce.py          check the files, score the answers again, print the headline numbers (seconds)
  python3 reproduce.py --full   also run the registered statistical analysis and compare it (minutes)"""
import collections, hashlib, json, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "03-harness/harness"), str(ROOT / "03-harness/harness-spec")]
CARDS = ROOT / "03-harness/harness-spec/scenario_cards_v1.2.json"
ANSWERS = ROOT / "05-results/study/answers.jsonl"
REG = ROOT / "05-results/study/scores-registered.jsonl"
ALT = ROOT / "05-results/study/scores-hand-checkers-reading.jsonl"
PAIRS = [("registered", REG), ("hand-checkers-reading", ALT)]
SKIP = ("outcomes_path", "cards_path", "cards_sha256")   # the card file here has no reserve set, so its SHA-256 differs
def lines(p): return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
def say(what, ok):
    print(f"{'OK  ' if ok else 'FAIL'} {what}")
    if not ok: sys.exit(1)

from scorer import replay_logs_to_outcomes
bad = [l for l in (ROOT / "MANIFEST.sha256").read_text().splitlines() if l.strip()
       and hashlib.sha256((ROOT / l[66:]).read_bytes()).hexdigest() != l[:64]]
say("every file matches MANIFEST.sha256", not bad)
tmp = Path(tempfile.mkdtemp())
replay_logs_to_outcomes(ANSWERS, CARDS, tmp / "again.jsonl")
key = lambda o: (o["item_id"], o["model_family"], o["run_id"])
say("scoring the 4,320 released answers again gives the released scores", sorted(lines(tmp / "again.jsonl"), key=key) == sorted(lines(REG), key=key))
for name, f in PAIRS:
    n, e = collections.Counter(), collections.Counter()
    for o in lines(f):
        if o["run_id"] == "r1" and o["interpretation_error"] is not None:
            n[o["language"]] += 1; e[o["language"]] += o["interpretation_error"]
    print(f"\n{name}: messages misread, first answers"); [print(f"  {l:4} {e[l]:3}/{n[l]}  {100*e[l]/n[l]:.1f}%") for l in ("EN", "HA", "PCM", "CS")]
if "--full" in sys.argv:
    from analysis import run_analysis
    items = json.loads((ROOT / "04-scenarios/items_eval.json").read_text(encoding="utf-8"))
    read = {i for i, v in items.items() if v.get("check") != "not_sampled"}
    def close(a, b):
        if isinstance(a, dict): return isinstance(b, dict) and a.keys() == b.keys() and all(k in SKIP or close(a[k], b[k]) for k in a)
        if isinstance(a, list): return isinstance(b, list) and len(a) == len(b) and all(map(close, a, b))
        if isinstance(a, float) or isinstance(b, float):
            try: return a == b or (a != a and b != b) or abs(a - b) <= 1e-6 * max(1, abs(a))
            except TypeError: return False
        return a == b
    def diff(a, b, at=""):
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b)): diff(a.get(k), b.get(k), f"{at}/{k}")
        elif not close(a, b): print("  differs:", at, str(a)[:90], "|", str(b)[:90])
    print()
    for name, f in PAIRS:
        run_analysis(f, CARDS, tmp / f"{name}.json", tmp / f"{name}.md", checked_items=read)
        a, b = (json.loads(p.read_text(encoding="utf-8")) for p in (tmp / f"{name}.json", ROOT / f"05-results/analysis/results-{name}.json"))
        if not close(a, b): diff(a, b)
        say(f"the analysis gives the released results: {name}", close(a, b))
