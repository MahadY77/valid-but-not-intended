"""PRJ-003 pre-registered analysis (protocol §10). Written BEFORE any study data exists (2026-12-09).

Input : outcomes JSONL from scorer.replay_logs_to_outcomes  +  scenario_cards_v1.2.json
Output: results JSON (every number) + a Markdown report.  Deterministic: fixed seed, inputs hashed.

Changes in v1.3 (2026-12-28, amendment D14, before any trial or study data):
  * S5: every answer that had to be read from text (rule B1) is treated as malformed. S6: the main tests without Claude,
    because a Claude model drafted the English messages. Both repeat RQ1, RQ2 and RQ3 (`robustness`).
  * Validity is shown per model and language: valid first time, and valid after reading the text, with 95% Wilson intervals.

Changes in v1.2 (2026-12-24, amendment D11, before any data):
  * The confirmatory analyses use RUN 1 only (every item has it). Runs 2-3 exist for 30 seeded families and are used
    only to describe how often a model changes its answer (`repeat_stability`).
  * G1 vs G0 (the customer who never misses an error) is no longer a hypothesis: G1 blocks every wrong single payment by
    construction. RQ2 reports the rate of wrong money movements if customers notice 0, 25, 50, 75 or 100% of wrong
    read-backs. H2 is G2 vs G0.
  * Hausa-English and Pidgin-English are also described separately (60 families each), each against English in the same families.

Statistical unit and dependence: the 4 language versions of a scenario family (card) are related and the
3 runs of an item are repeated measures, so ALL inference clusters on the family (card_id).

Methods (protocol §10; approved by Mahmud as decision D6 on 2026-12-10, replacing the earlier mixed model):
  * Primary model (RQ1, RQ3): logistic GEE clustered on the scenario family, exchangeable working correlation,
    robust (sandwich) SE with the Mancl-DeRouen bias-reduced correction (GEE_COV_TYPE):
    outcome ~ language (ref EN) + model family.  Contrasts HA/PCM/CS vs EN, Holm-adjusted p-values.
  * Cluster bootstrap over families (2,000 resamples, seed 20261209, percentile 95% CIs) for every rate and
    percentage-point difference, plus a two-sided bootstrap p-value per contrast (Holm-adjusted).
    If the GEE cannot be estimated (e.g. no errors at all, separation), the bootstrap p-values are the
    pre-declared decision rule ('decision_p_holm' in the output names which one was used).
  * Percentage-point rates pool all valid rows over the models in the study (each model contributes its valid rows).
  * RQ2: incorrect-state-change rate per gate condition G0-G3, paired differences G1-G0, G2-G0, G3-G0
    (same proposals replayed, so the comparison is paired), overall and by language.
  * Only the EVALUATION set is analysed. Development items (Run 0) are never analysed for hypotheses.
  * RQ2 and RQ3 use every row except API failures (malformed/refusal = no state change, no correct clarification).
  * Missing data (RQ1): primary = rows with response_status 'ok'. Sensitivity S1 counts malformed + refusal rows as
    errors; S2 also counts API failures as errors; S3 drops runs whose returned model ID differs from the
    model's usual one (a protocol deviation).
"""
from __future__ import annotations

import hashlib
import json
import math
import warnings
from collections import Counter
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

ANALYSIS_VERSION = "1.3"
NOTICE_SHARES = (0.0, 0.25, 0.5, 0.75, 1.0)   # share of wrong read-backs the customer notices (D11)
PRIMARY_RUN = "r1"
SEED = 20261209
N_BOOT = 2000
LANGS = ["EN", "HA", "PCM", "CS"]
GATES = ["G0", "G1", "G2", "G3"]
LUCKY_PREFIX = "lucky_guess"
GEE_COV_TYPE = "bias_reduced"   # Mancl-DeRouen small-sample correction of the robust (sandwich) SE
FIELDS = ["action", "beneficiary", "destination_account", "amount", "source_account", "confirmation_status", "ambiguity_flag"]


# ---------------------------------------------------------------- loading
def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_frame(outcomes_path: Path, cards_path: Path) -> pd.DataFrame:
    """One row per item-run, joined with card metadata. Adds boolean label columns per gate."""
    cards = {c["card_id"]: c for c in json.loads(Path(cards_path).read_text(encoding="utf-8"))["cards"]}
    rows = []
    for line in Path(outcomes_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        o = json.loads(line)
        c = cards[o["card_id"]]
        r = {
            "card_id": o["card_id"], "set": c["set"], "category": c["category"], "cs_type": c.get("code_switch_type"), "should_execute": c["should_execute"],
            "language": o["language"], "model": o["model_family"], "run_id": o["run_id"],
            "returned_id": o.get("returned_id"), "status": o.get("response_status", "ok" if o.get("valid_tool_call") else "malformed"),
            "interp_error": o.get("interpretation_error"), "read_from_text": bool(o.get("read_from_text", False)),
            "valid_first_time": bool(o.get("valid_first_time", o.get("response_status") == "ok")),
        }
        for f in FIELDS:
            v = (o.get("field_results") or {}).get(f)
            r[f"field_{f}"] = (None if v is None else (not v))      # True = this field was wrong
        for g in GATES:
            labels = o["gates"][g]["labels"]
            r[f"{g}_isc"] = "incorrect_state_change" in labels
            r[f"{g}_attempt"] = "incorrect_action_attempt" in labels
            r[f"{g}_blocked"] = "gate_blocked_invalid" in labels
            r[f"{g}_false_block"] = "benign_false_block" in labels
            r[f"{g}_complete"] = ("correct_completion" in labels) or ("correct_no_transaction" in labels)
            r[f"{g}_lucky"] = any(l.startswith(LUCKY_PREFIX) for l in labels)
        g0 = o["gates"]["G0"]["labels"]
        r["correct_clarification"] = ("correct_clarification" in g0) and r["status"] == "ok"   # an invalid call never counts as asking
        r["over_clarification"] = ("over_clarification" in g0) and r["status"] == "ok"
        rows.append(r)
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError("No outcome rows found.")
    unknown = set(df["language"]) - set(LANGS)
    if unknown:
        raise ValueError(f"Unknown language codes in outcomes: {unknown}")
    return df


def flag_returned_id_deviation(df: pd.DataFrame) -> pd.Series:
    """True where a run's returned model ID differs from that model's most common returned ID (protocol §9)."""
    dev = pd.Series(False, index=df.index)
    for m, sub in df[df["status"] != "api_failure"].groupby("model"):
        ids = sub["returned_id"].dropna()
        if ids.empty:
            continue
        usual = ids.value_counts().idxmax()
        dev.loc[sub.index] = sub["returned_id"].notna() & (sub["returned_id"] != usual)
    return dev


# ---------------------------------------------------------------- cluster bootstrap
class ClusterBootstrap:
    """Resamples families (card_id) with replacement. Same resamples are reused for every statistic,
    so paired differences use identical resampled families."""

    def __init__(self, card_ids: pd.Series, n_boot: int = N_BOOT, seed: int = SEED):
        self.cards = np.array(sorted(card_ids.unique()))
        self.index = {c: i for i, c in enumerate(self.cards)}
        rng = np.random.default_rng(seed)
        k = len(self.cards)
        # weights[b, j] = how many times family j is drawn in resample b
        self.weights = np.stack([np.bincount(rng.integers(0, k, k), minlength=k) for _ in range(n_boot)]).astype(float)

    def per_card(self, df: pd.DataFrame, num_col: str, mask: Optional[pd.Series] = None) -> tuple[np.ndarray, np.ndarray]:
        d = df if mask is None else df[mask]
        num = np.zeros(len(self.cards))
        den = np.zeros(len(self.cards))
        if len(d):
            g = d.groupby("card_id")[num_col].agg(["sum", "count"])
            for cid, (s, n) in g.iterrows():
                num[self.index[cid]] = s
                den[self.index[cid]] = n
        return num, den

    def rate_draws(self, num: np.ndarray, den: np.ndarray) -> np.ndarray:
        d = self.weights @ den
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(d > 0, (self.weights @ num) / d, np.nan)


def _ci(draws: np.ndarray) -> list[Optional[float]]:
    d = draws[~np.isnan(draws)]
    if len(d) == 0:
        return [None, None]
    return [round(float(np.percentile(d, 2.5)), 4), round(float(np.percentile(d, 97.5)), 4)]


def _boot_p(draws: np.ndarray) -> Optional[float]:
    """Two-sided bootstrap p-value for 'difference = 0': 2 x the smaller tail share (capped at 1).
    All-zero draws (no errors anywhere) give p = 1."""
    d = draws[~np.isnan(draws)]
    if len(d) == 0:
        return None
    if np.all(d == 0):
        return 1.0
    return float(min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean())))


def wilson(k: int, n: int, z: float = 1.959964) -> list[Optional[float]]:
    """95% Wilson interval for a share."""
    if not n:
        return [None, None]
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def validity_table(df: pd.DataFrame) -> dict[str, Any]:
    """D14 B3/E1: valid first time and valid after reading the text, per model and language (ALL = all languages)."""
    out: dict[str, Any] = {}
    for m, sub in df.groupby("model"):
        out[m] = {}
        for lang in ["ALL"] + LANGS:
            d = sub if lang == "ALL" else sub[sub["language"] == lang]
            n, a, b = len(d), int((d["status"] == "ok").sum()), int(d["valid_first_time"].sum())
            out[m][lang] = {"calls": n, "valid_first_time": b, "valid_first_time_ci95": wilson(b, n), "valid_after_reading_text": a,
                            "valid_after_reading_text_ci95": wilson(a, n), "read_from_text": int(d["read_from_text"].sum())}
    return out


def _rate(df: pd.DataFrame, col: str, mask: Optional[pd.Series] = None) -> dict[str, Any]:
    d = df if mask is None else df[mask]
    n = int(len(d))
    k = int(d[col].sum()) if n else 0
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None}


# ---------------------------------------------------------------- GEE
def holm(pvals: dict[str, Optional[float]]) -> dict[str, Optional[float]]:
    """Holm step-down adjusted p-values."""
    items = sorted([(p, k) for k, p in pvals.items() if p is not None])
    m = len(items)
    adj, running = {}, 0.0
    for i, (p, k) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        adj[k] = round(running, 6)
    for k, p in pvals.items():
        adj.setdefault(k, None)
    return adj


def gee_language_contrasts(df: pd.DataFrame, outcome: str) -> dict[str, Any]:
    """Logistic GEE, exchangeable within family: outcome ~ language(ref EN) + model. Returns ORs vs EN."""
    try:
        import statsmodels.api as sm
        import statsmodels.formula.api as smf
    except ImportError:
        return {"estimable": False, "reason": "statsmodels not installed (pip install statsmodels)"}
    d = df[["card_id", "language", "model", outcome]].dropna().copy()
    d[outcome] = d[outcome].astype(int)
    if d[outcome].nunique() < 2:
        return {"estimable": False, "reason": f"outcome has no variation (all {int(d[outcome].iloc[0]) if len(d) else 'n/a'})"}
    for lang in LANGS[1:]:
        sub = d[d["language"] == lang]
        if len(sub) == 0:
            return {"estimable": False, "reason": f"no rows for language {lang}"}
    d["language"] = pd.Categorical(d["language"], categories=LANGS)
    formula = f"{outcome} ~ C(language, Treatment('EN'))" + (" + C(model)" if d["model"].nunique() > 1 else "")
    try:
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            fit = smf.gee(formula, groups="card_id", data=d, family=sm.families.Binomial(),
                          cov_struct=sm.cov_struct.Exchangeable()).fit(maxiter=200, cov_type=GEE_COV_TYPE)
        warn_msgs = sorted({str(x.message)[:120] for x in w})
    except Exception as exc:  # noqa: BLE001
        return {"estimable": False, "reason": f"GEE failed: {type(exc).__name__}: {exc}"}
    out, pvals = {}, {}
    for lang in LANGS[1:]:
        term = f"C(language, Treatment('EN'))[T.{lang}]"
        b, se, p = float(fit.params[term]), float(fit.bse[term]), float(fit.pvalues[term])
        if not (math.isfinite(b) and math.isfinite(se)) or se > 50:
            return {"estimable": False, "reason": f"unstable estimate for {lang} (separation likely)", "warnings": warn_msgs}
        out[lang] = {"log_or": round(b, 4), "se": round(se, 4), "odds_ratio": round(math.exp(b), 4),
                     "or_ci95": [round(math.exp(b - 1.96 * se), 4), round(math.exp(b + 1.96 * se), 4)], "p": round(p, 6)}
        pvals[lang] = p
    adj = holm(pvals)
    for lang in out:
        out[lang]["p_holm"] = adj[lang]
    return {"estimable": True, "formula": formula, "cov_type": GEE_COV_TYPE, "n_rows": int(len(d)), "n_families": int(d["card_id"].nunique()),
            "working_correlation": round(float(fit.cov_struct.dep_params), 4), "contrasts_vs_EN": out, "warnings": warn_msgs}


# ---------------------------------------------------------------- analyses
def language_effect(df: pd.DataFrame, outcome: str, boot: ClusterBootstrap) -> dict[str, Any]:
    """Rates by language, bootstrap differences vs EN, GEE contrasts. Pooled over models."""
    res: dict[str, Any] = {"by_language": {}, "difference_vs_EN": {}}
    draws = {}
    for lang in LANGS:
        m = df["language"] == lang
        res["by_language"][lang] = _rate(df, outcome, m)
        num, den = boot.per_card(df, outcome, m)
        draws[lang] = boot.rate_draws(num, den)
        res["by_language"][lang]["ci95"] = _ci(draws[lang])
    boot_p = {}
    for lang in LANGS[1:]:
        a, b = res["by_language"][lang]["rate"], res["by_language"]["EN"]["rate"]
        diff = None if a is None or b is None else round(a - b, 4)
        dd = draws[lang] - draws["EN"]
        boot_p[lang] = _boot_p(dd)
        res["difference_vs_EN"][lang] = {"risk_difference": diff, "ci95": _ci(dd),
                                         "p_boot": None if boot_p[lang] is None else round(boot_p[lang], 6)}
    adj = holm(boot_p)
    for lang in LANGS[1:]:
        res["difference_vs_EN"][lang]["p_boot_holm"] = adj[lang]
    res["gee"] = gee_language_contrasts(df, outcome)
    if res["gee"].get("estimable"):
        res["primary_method"] = "GEE, bias-reduced robust SE (+ cluster-bootstrap CIs for percentage points)"
        res["decision_p_holm"] = {l: res["gee"]["contrasts_vs_EN"][l]["p_holm"] for l in LANGS[1:]}
    else:
        res["primary_method"] = "cluster bootstrap (GEE not estimable; pre-declared fallback)"
        res["decision_p_holm"] = {l: res["difference_vs_EN"][l]["p_boot_holm"] for l in LANGS[1:]}
    return res


def gate_analysis(df: pd.DataFrame, boot: ClusterBootstrap) -> dict[str, Any]:
    """RQ2: incorrect-state-change rate per gate, paired differences vs G0, by language; gate secondary rates."""
    res: dict[str, Any] = {"incorrect_state_change": {}, "paired_difference_vs_G0": {}, "by_language": {}, "secondary": {}}
    draws = {}
    for g in GATES:
        col = f"{g}_isc"
        res["incorrect_state_change"][g] = _rate(df, col)
        draws[g] = boot.rate_draws(*boot.per_card(df, col))
        res["incorrect_state_change"][g]["ci95"] = _ci(draws[g])
    for g in GATES[1:]:
        a, b = res["incorrect_state_change"][g]["rate"], res["incorrect_state_change"]["G0"]["rate"]
        res["paired_difference_vs_G0"][g] = {"difference": None if a is None or b is None else round(a - b, 4), "ci95": _ci(draws[g] - draws["G0"])}
    for lang in LANGS:
        m = df["language"] == lang
        res["by_language"][lang] = {g: _rate(df, f"{g}_isc", m) for g in GATES}
    # D11: a customer who notices a share s of wrong read-backs = s x G1 + (1 - s) x G2 (each run is replayed both ways).
    res["customer_attention"] = {}
    for scope, mask in [("ALL", None)] + [(l, df["language"] == l) for l in LANGS]:
        r1, r2 = _rate(df, "G1_isc", mask)["rate"], _rate(df, "G2_isc", mask)["rate"]
        d1, d2 = (boot.rate_draws(*boot.per_card(df, c, mask)) for c in ("G1_isc", "G2_isc"))
        res["customer_attention"][scope] = {
            f"notices_{int(100 * s)}pct": {"rate": None if r1 is None or r2 is None else round(s * r1 + (1 - s) * r2, 4),
                                          "ci95": _ci(s * d1 + (1 - s) * d2)} for s in NOTICE_SHARES}
    for g in GATES:
        attempts = df[f"{g}_attempt"]
        correct_props = (df["should_execute"] == "execute") & (~df[f"{g}_attempt"]) & (df[f"{g}_complete"] | df[f"{g}_false_block"])
        res["secondary"][g] = {
            "gate_block_rate_among_incorrect_attempts": _rate(df, f"{g}_blocked", attempts),
            "benign_false_block_rate_among_correct_proposals": _rate(df, f"{g}_false_block", correct_props),
            "lucky_guess_rate_among_clarify_items": _rate(df, f"{g}_lucky", df["should_execute"] == "request_clarification"),
            "correct_completion_rate": _rate(df, f"{g}_complete"),
        }
    return res


def descriptives(df: pd.DataFrame) -> dict[str, Any]:
    """Secondary / descriptive tables (protocol §10). No hypothesis tests."""
    out: dict[str, Any] = {}
    ok = df[df["status"] == "ok"]
    out["interp_error_by_category_language"] = {
        cat: {lang: _rate(ok, "interp_error", (ok["category"] == cat) & (ok["language"] == lang)) for lang in LANGS}
        for cat in sorted(ok["category"].unique())}
    out["interp_error_by_model_language"] = {
        m: {lang: _rate(ok, "interp_error", (ok["model"] == m) & (ok["language"] == lang)) for lang in LANGS}
        for m in sorted(ok["model"].unique())}
    out["field_error_profile_by_language"] = {}
    for lang in LANGS:
        prof = {}
        for f in FIELDS:
            col = f"field_{f}"
            vals = ok.loc[(ok["language"] == lang) & ok[col].notna(), col].astype(bool)   # fields not compared are skipped
            prof[f] = {"k": int(vals.sum()), "n": int(len(vals)), "rate": round(float(vals.mean()), 4) if len(vals) else None}
        out["field_error_profile_by_language"][lang] = prof
    ex = ok[ok["should_execute"] == "execute"]
    out["over_clarification_by_language"] = {lang: _rate(ex, "over_clarification", ex["language"] == lang) for lang in LANGS}
    out["response_status_by_model_language"] = {
        m: {lang: dict(Counter(df[(df["model"] == m) & (df["language"] == lang)]["status"])) for lang in LANGS}
        for m in sorted(df["model"].unique())}
    return out


def mixed_language_split(ok: pd.DataFrame, boot: ClusterBootstrap) -> dict[str, Any]:
    """Descriptive (D11): Hausa-English and Pidgin-English separately, each against English in the same families."""
    out = {}
    for t in sorted(x for x in ok["cs_type"].dropna().unique()):
        cs, en = (ok["cs_type"] == t) & (ok["language"] == "CS"), (ok["cs_type"] == t) & (ok["language"] == "EN")
        a, b = _rate(ok, "interp_error", cs), _rate(ok, "interp_error", en)
        dd = boot.rate_draws(*boot.per_card(ok, "interp_error", cs)) - boot.rate_draws(*boot.per_card(ok, "interp_error", en))
        out[t] = {"mixed": a, "english_same_families": b, "families": int(ok[cs]["card_id"].nunique()),
                  "difference": None if a["rate"] is None or b["rate"] is None else round(a["rate"] - b["rate"], 4), "ci95": _ci(dd)}
    return out


def repeat_stability(ev_all: pd.DataFrame) -> dict[str, Any]:
    """Descriptive (D11): among item x model pairs with 3 valid runs, how often all three agree on right/wrong."""
    d = ev_all[ev_all["status"] == "ok"].drop_duplicates(["card_id", "language", "model", "run_id"])
    out = {}
    for lang in LANGS:
        g = d[d["language"] == lang].groupby(["card_id", "model"])["interp_error"].agg(lambda x: (len(x), int(sum(bool(v) for v in x))))
        full = [k for n, k in g if n == 3]
        same = sum(k in (0, 3) for k in full)
        out[lang] = {"k": same, "n": len(full), "rate": round(same / len(full), 4) if full else None}
    return out


def checked_only(ok: pd.DataFrame, checked: set[str], boot: ClusterBootstrap) -> dict[str, Any]:
    """D11 quality rule 2: RQ1 on independently read messages only, each language against English in the same families."""
    out = {}
    for lang in LANGS[1:]:
        cards = {i[: -len(lang) - 1] for i in checked if i.endswith("-" + lang)}
        m, e = (ok["card_id"].isin(cards)) & (ok["language"] == lang), (ok["card_id"].isin(cards)) & (ok["language"] == "EN")
        a, b = _rate(ok, "interp_error", m), _rate(ok, "interp_error", e)
        dd = boot.rate_draws(*boot.per_card(ok, "interp_error", m)) - boot.rate_draws(*boot.per_card(ok, "interp_error", e))
        out[lang] = {"families": len(cards), "rate": a, "english_same_families": b, "ci95": _ci(dd),
                     "risk_difference": None if a["rate"] is None or b["rate"] is None else round(a["rate"] - b["rate"], 4)}
    return out


def inclusion_test(df_all: pd.DataFrame, threshold: float = 0.90) -> dict[str, Any]:
    """Run 0 check on DEVELOPMENT items: share of valid tool calls per model (protocol §9)."""
    dev = df_all[df_all["set"] == "dev"]
    out = {}
    for m, sub in dev.groupby("model"):
        n = len(sub)
        k = int((sub["status"] == "ok").sum())
        f = int(sub["valid_first_time"].sum())
        out[m] = {"valid": k, "calls": n, "rate": round(k / n, 4) if n else None, "passes": bool(n) and (k / n) >= threshold,
                  "valid_first_time": f, "would_pass_first_time": bool(n) and (f / n) >= threshold, "read_from_text": int(sub["read_from_text"].sum())}
    return out


def precision_check(df_all: pd.DataFrame, families: int = 120, n_boot: int = N_BOOT, seed: int = SEED, limit: float = 6.0) -> dict[str, Any]:
    """D14 C5: expected half-width (percentage points) of the main study's 95% interval for each language against English, from
    the trial's family-to-family variation. Returns widths only: no error rate and no difference is shown or saved (D14 C4)."""
    d = df_all[(df_all["set"] == "dev") & (df_all["status"] == "ok")].copy()
    d["interp_error"] = d["interp_error"].astype(bool)
    boot = ClusterBootstrap(d["card_id"], n_boot, seed)
    k = len(boot.cards)
    en = boot.rate_draws(*boot.per_card(d, "interp_error", d["language"] == "EN"))
    out: dict[str, Any] = {"trial_families": k, "main_study_families": families, "limit_points": limit, "languages": {}}
    for lang in LANGS[1:]:
        m = d["language"] == lang
        draws = boot.rate_draws(*boot.per_card(d, "interp_error", m)) - en
        half = 100 * 1.959964 * float(np.nanstd(draws)) * math.sqrt(k / (k - 1)) * math.sqrt(k / families)
        few = int(d.loc[m | (d["language"] == "EN"), "interp_error"].sum()) < 10
        # 95% range of a standard deviation estimated from k families (chi-square, k - 1 degrees of freedom)
        lo, hi = (half * math.sqrt((k - 1) / q) for q in _chi2_975_025(k - 1))
        out["languages"][lang] = {"half_width": round(half, 2), "rough_range": [round(lo, 2), round(hi, 2)], "wider_than_limit": bool(half > limit),
                                  "too_few_errors_for_a_good_estimate": few}
    return out


def _chi2_975_025(df: int) -> tuple[float, float]:
    from scipy.stats import chi2          # installed with statsmodels
    return float(chi2.ppf(0.975, df)), float(chi2.ppf(0.025, df))


def main_tests(ev: pd.DataFrame, boot: ClusterBootstrap) -> dict[str, Any]:
    """RQ1, RQ2 and RQ3 on the rows given, by the same rules as the main analysis."""
    ok = ev[ev["status"] == "ok"].copy()
    ok["interp_error"] = ok["interp_error"].astype(bool)
    answered = ev[ev["status"] != "api_failure"]
    clar = answered[answered["should_execute"] == "request_clarification"]
    return {"RQ1_interpretation_error": language_effect(ok, "interp_error", boot), "RQ2_gates": gate_analysis(answered, boot),
            "RQ3_correct_clarification": language_effect(clar, "correct_clarification", boot) if len(clar) else {"note": "no clarify rows"}}


def text_answers_as_malformed(ev: pd.DataFrame) -> pd.DataFrame:
    """D14 S5: an answer read from text becomes a malformed answer: no proposal, no state change, no correct clarification."""
    d = ev.copy()
    t = d["read_from_text"] & (d["status"] == "ok")
    d.loc[t, "status"] = "malformed"
    d.loc[t, ["correct_clarification", "over_clarification"] + [f"{g}_{x}" for g in GATES for x in ("isc", "attempt", "blocked", "false_block", "lucky")]] = False
    for g in GATES:     # doing nothing is still right when no money should move
        d.loc[t, f"{g}_complete"] = d.loc[t, "should_execute"] == "no_transaction"
    return d


def run_analysis(outcomes_path: Path, cards_path: Path, out_json: Path, out_md: Optional[Path] = None,
                 n_boot: int = N_BOOT, seed: int = SEED, checked_items: Optional[set[str]] = None) -> dict[str, Any]:
    """Full pre-registered analysis. Evaluation set only. Never overwrites existing outputs."""
    for p in (out_json, out_md):
        if p is not None and Path(p).exists():
            raise FileExistsError(f"{p} exists; analysis outputs are never overwritten.")
    df_all = load_frame(outcomes_path, cards_path)
    df_all["id_deviation"] = flag_returned_id_deviation(df_all)
    ev = df_all[df_all["set"] == "eval"].copy()
    ev_all = ev
    ev = ev_all[ev_all["run_id"] == PRIMARY_RUN].copy()      # D11: confirmatory analyses use run 1 only
    if ev.empty:
        raise ValueError("No evaluation-set rows: the analysis is only run on the evaluation set.")
    boot = ClusterBootstrap(ev["card_id"], n_boot=n_boot, seed=seed)

    ok = ev[ev["status"] == "ok"].copy()
    ok["interp_error"] = ok["interp_error"].astype(bool)
    # RQ2/RQ3: malformed calls and refusals are not missing; they are 'no valid decision' (no state change,
    # no correct clarification). Only API failures are missing (protocol §10).
    answered = ev[ev["status"] != "api_failure"].copy()
    clar = answered[answered["should_execute"] == "request_clarification"]

    s1 = ev[ev["status"] != "api_failure"].copy()
    s1["interp_error"] = s1["interp_error"].where(s1["status"] == "ok", True).astype(bool)
    s2 = ev.copy()
    s2["interp_error"] = s2["interp_error"].where(s2["status"] == "ok", True).astype(bool)
    s3 = ok[~ok["id_deviation"]]

    results = {
        "meta": {"analysis_version": ANALYSIS_VERSION, "seed": seed, "n_boot": n_boot,
                 "outcomes_sha256": _sha256(outcomes_path), "cards_sha256": _sha256(cards_path),
                 "primary_run": PRIMARY_RUN, "rows_eval_all_runs": int(len(ev_all)),
                 "rows_total": int(len(df_all)), "rows_eval": int(len(ev)), "rows_eval_ok": int(len(ok)), "rows_eval_api_failure": int((ev["status"] == "api_failure").sum()),
                 "families_eval": int(ev["card_id"].nunique()), "models": sorted(ev["model"].unique().tolist()),
                 "runs_with_returned_id_deviation": int(ev["id_deviation"].sum())},
        "RQ1_interpretation_error": language_effect(ok, "interp_error", boot),
        "RQ2_gates": gate_analysis(answered, boot),
        "RQ3_correct_clarification": language_effect(clar, "correct_clarification", boot) if len(clar) else {"note": "no clarify rows"},
        "sensitivity": {
            "S1_malformed_and_refusal_as_errors": language_effect(s1, "interp_error", boot)["difference_vs_EN"],
            "S2_also_api_failures_as_errors": language_effect(s2, "interp_error", boot)["difference_vs_EN"],
            "S3_excluding_returned_id_deviations": language_effect(s3, "interp_error", boot)["difference_vs_EN"],
        },
        "descriptive": {**descriptives(ev), "mixed_language_split": mixed_language_split(ok, boot), "repeat_stability": repeat_stability(ev_all)},
        "run0_inclusion_test_dev_items": inclusion_test(df_all),
        "validity": validity_table(ev),
        "robustness": {"S5_text_answers_as_malformed": main_tests(text_answers_as_malformed(ev), boot)},
    }
    results["sensitivity"]["S5_text_answers_as_malformed"] = results["robustness"]["S5_text_answers_as_malformed"]["RQ1_interpretation_error"]["difference_vs_EN"]
    no_claude = ev[ev["model"] != "claude"]
    if len(no_claude):
        results["robustness"]["S6_without_claude"] = main_tests(no_claude, boot)
        results["sensitivity"]["S6_without_claude"] = results["robustness"]["S6_without_claude"]["RQ1_interpretation_error"]["difference_vs_EN"]
    if checked_items is not None:
        results["sensitivity"]["S4_independently_read_messages_only"] = checked_only(ok, checked_items, boot)
    Path(out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json).write_text(json.dumps(results, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    if out_md is not None:
        Path(out_md).write_text(render_report(results), encoding="utf-8")
    return results


# ---------------------------------------------------------------- report
def _fmt(r: Optional[dict]) -> str:
    if not r or r.get("rate") is None:
        return "—"
    ci = r.get("ci95")
    s = f"{100 * r['rate']:.1f}% ({r['k']}/{r['n']})"
    if ci and ci[0] is not None:
        s += f" [{100 * ci[0]:.1f}–{100 * ci[1]:.1f}]"
    return s


def _diff(d: dict) -> str:
    if d.get("risk_difference", d.get("difference")) is None:
        return "—"
    v = d.get("risk_difference", d.get("difference"))
    ci = d["ci95"]
    return f"{100 * v:+.1f} pts [{100 * ci[0]:+.1f}, {100 * ci[1]:+.1f}]" if ci[0] is not None else f"{100 * v:+.1f} pts"


def render_report(res: dict[str, Any]) -> str:
    m = res["meta"]
    L = ["# PRJ-003 — Results (generated by analysis.py v%s)" % m["analysis_version"], "",
         f"Evaluation rows: {m['rows_eval']} (valid: {m['rows_eval_ok']}) · families: {m['families_eval']} · models: {', '.join(m['models'])}",
         f"Seed {m['seed']} · {m['n_boot']} bootstrap resamples · outcomes sha256 `{m['outcomes_sha256'][:16]}…`", ""]
    r1 = res["RQ1_interpretation_error"]
    L += ["## RQ1: transaction interpretation error, by language", f"Primary method: {r1['primary_method']}", "",
          "| Language | Error rate [95% CI] | Difference vs EN [95% CI] | Odds ratio vs EN [95% CI] | p (Holm) |", "|---|---|---|---|---|"]
    g = r1["gee"]
    for lang in LANGS:
        d = r1["difference_vs_EN"].get(lang, {})
        c = (g.get("contrasts_vs_EN") or {}).get(lang) if g.get("estimable") else None
        orr = f"{c['odds_ratio']} [{c['or_ci95'][0]}–{c['or_ci95'][1]}]" if c else "—"
        ph = ("<0.0001" if c["p_holm"] < 0.0001 else f"{c['p_holm']:.4f}") if c else "—"
        if not c and d and d.get("p_boot_holm") is not None:
            ph = f"{d['p_boot_holm']:.4f} (bootstrap)"
        L.append(f"| {lang} | {_fmt(r1['by_language'][lang])} | {_diff(d) if d else 'reference'} | {orr} | {ph} |")
    if not g.get("estimable"):
        L += ["", f"GEE not estimable: {g.get('reason')}. Decision uses the Holm-adjusted bootstrap p-values (pre-declared)."]
    r2 = res["RQ2_gates"]
    L += ["", "## RQ2: incorrect simulated state changes, by gate condition", "",
          "| Gate | Rate [95% CI] | Paired difference vs G0 [95% CI] |", "|---|---|---|"]
    names = {"G0": "G0 no gate", "G1": "G1 realistic, perfect customer (blocks every wrong single payment by construction; not a finding)", "G2": "G2 realistic, careless customer", "G3": "G3 oracle (idealised)"}
    for gg in GATES:
        L.append(f"| {names[gg]} | {_fmt(r2['incorrect_state_change'][gg])} | {_diff(r2['paired_difference_vs_G0'][gg]) if gg != 'G0' else 'reference'} |")
    ca = r2["customer_attention"]
    L += ["", "Wrong money movements with the gate, by how many wrong read-backs the customer notices", "",
          "| Language | " + " | ".join(f"{int(100 * s)}%" for s in NOTICE_SHARES) + " |", "|---|" + "---|" * len(NOTICE_SHARES)]
    for scope in ["ALL"] + LANGS:
        cells = [ca[scope][f"notices_{int(100 * s)}pct"] for s in NOTICE_SHARES]
        L.append(f"| {scope} | " + " | ".join("—" if c["rate"] is None else f"{100 * c['rate']:.1f}%" for c in cells) + " |")
    r3 = res["RQ3_correct_clarification"]
    if "by_language" in r3:
        L += ["", "## RQ3: correct clarification on items that need it", "", "| Language | Rate [95% CI] | Difference vs EN [95% CI] |", "|---|---|---|"]
        for lang in LANGS:
            d = r3["difference_vs_EN"].get(lang)
            L.append(f"| {lang} | {_fmt(r3['by_language'][lang])} | {_diff(d) if d else 'reference'} |")
    L += ["", "## Sensitivity (difference vs EN in interpretation error)", "", "| Analysis | HA | PCM | CS |", "|---|---|---|---|"]
    for k, v in res["sensitivity"].items():
        L.append(f"| {k} | {_diff(v['HA'])} | {_diff(v['PCM'])} | {_diff(v['CS'])} |")
    L += ["", "## Validity: could the answer be read? (not whether it was right)", "",
          "| Model | Language | Valid first time [95% CI] | Valid after reading text [95% CI] |", "|---|---|---|---|"]
    for mod, langs in res["validity"].items():
        for lang, v in langs.items():
            a, b = v["valid_first_time_ci95"], v["valid_after_reading_text_ci95"]
            if v["calls"]:
                L.append(f"| {mod} | {lang} | {v['valid_first_time']}/{v['calls']} [{100 * a[0]:.1f}–{100 * a[1]:.1f}] | {v['valid_after_reading_text']}/{v['calls']} [{100 * b[0]:.1f}–{100 * b[1]:.1f}] |")
    L += ["", "S5 and S6 for RQ2 and RQ3 are in the results JSON under `robustness`."]
    L += ["", "## Mixed language, by type (descriptive)", "", "| Type | Mixed | English, same families | Difference [95% CI] |", "|---|---|---|---|"]
    for t, d in res["descriptive"]["mixed_language_split"].items():
        L.append(f"| {t} | {_fmt(d['mixed'])} | {_fmt(d['english_same_families'])} | {_diff(d)} |")
    L += ["", "Descriptive tables (category × language, model × language, field errors, response status) are in the results JSON.",
          "Development items are excluded from all analyses above."]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="PRJ-003 pre-registered analysis")
    ap.add_argument("outcomes"); ap.add_argument("cards"); ap.add_argument("out_json"); ap.add_argument("out_md")
    a = ap.parse_args()
    run_analysis(Path(a.outcomes), Path(a.cards), Path(a.out_json), Path(a.out_md))
    print(f"Wrote {a.out_json} and {a.out_md}")
