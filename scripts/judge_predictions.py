"""Judge YouTube commentators' predictions against daily prices.

Reads  data/predictions.csv  (one prediction per row, appended by Claude)
       data/daily/<MARKET>.csv
Writes data/predictions.csv  (status / resolved_date / result filled in)
       data/judged_recent.md (predictions settled in the last 7 days)
       data/channel_stats.md (per-channel record: all-time and last 30 days)
       data/open_predictions.md (predictions still open, for Claude to read)

Only numeric or direction predictions on a known market are judged here.
Rows with market "OTHER" or direction "none" stay open for Claude to judge
(needs_claude=1). Nothing is ever deleted.

`made_date` is the first day the prediction applies: for a video published in the evening or on a holiday, the next trading day.

Rules (evaluated on bars from the prediction date up to and including the deadline):
  up    + target : hit when a high reaches target; miss if stop is touched first
  down  + target : hit when a low reaches target;  miss if stop is touched first
  range          : miss on the first close outside [range_low, range_high];
                   hit if every close stays inside until the deadline
  up/down only   : at the deadline, hit if the close moved in that direction
  flat           : at the deadline, hit if the close moved less than 0.5%
If the deadline passes and the rule cannot decide (no bars), the row is "expired".
"""
from __future__ import annotations

import csv
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LEDGER = DATA / "predictions.csv"
JST = timezone(timedelta(hours=9))

FIELDS = [
    "id", "made_date", "source", "channel", "video_url", "market", "direction",
    "target", "stop", "range_low", "range_high", "deadline", "basis", "summary",
    "status", "resolved_date", "result", "judged_by", "miss_reason", "needs_claude",
]
OPEN = "open"
FLAT_BAND = 0.005


def today_jst() -> date:
    return datetime.now(JST).date()


def num(v: str) -> float | None:
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def load_ledger() -> list[dict]:
    if not LEDGER.exists():
        return []
    with LEDGER.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in FIELDS:
            r.setdefault(k, "")
    return rows


def save_ledger(rows: list[dict]) -> None:
    with LEDGER.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


_price_cache: dict[str, pd.DataFrame | None] = {}


def prices(market: str) -> pd.DataFrame | None:
    if market not in _price_cache:
        p = DATA / "daily" / f"{market}.csv"
        _price_cache[market] = (
            pd.read_csv(p, parse_dates=["date"], index_col="date").sort_index() if p.exists() else None
        )
    return _price_cache[market]


def judge(r: dict, today: date) -> tuple[str, str, str] | None:
    """Return (status, resolved_date, result) or None to leave open."""
    market = r["market"].strip().upper()
    direction = r["direction"].strip().lower()
    made = pd.to_datetime(r["made_date"], errors="coerce")
    deadline = pd.to_datetime(r["deadline"], errors="coerce")
    if market in ("", "OTHER") or direction in ("", "none") or pd.isna(made):
        return None
    df = prices(market)
    if df is None:
        return None
    if pd.isna(deadline):
        deadline = made + pd.Timedelta(days=7)
    # Videos are usually published in the Japanese morning, so the bar dated on
    # the prediction day is the first one the prediction can be checked against.
    window = df[(df.index >= made) & (df.index <= deadline)]
    base = df[df.index < made]
    base_close = float(base["close"].iloc[-1]) if len(base) else None
    deadline_passed = pd.Timestamp(today) > deadline
    tgt, stp = num(r["target"]), num(r["stop"])
    lo, hi = num(r["range_low"]), num(r["range_high"])

    def fmt(x: float) -> str:
        return f"{x:,.4f}" if abs(x) < 10 else f"{x:,.2f}"

    if direction in ("up", "down") and tgt is not None:
        if base_close is not None and (
            (direction == "up" and tgt <= base_close) or (direction == "down" and tgt >= base_close)
        ):
            # Target is already on the wrong side of the price at prediction time:
            # probably a transcription mistake, so let Claude look at it.
            r["needs_claude"] = "1"
            r["result"] = f"目標{fmt(tgt)}が予想時の終値{fmt(base_close)}と逆側にあるため自動判定しない"
            return None
        for d, bar in window.iterrows():
            high, low = float(bar["high"]), float(bar["low"])
            stop_hit = stp is not None and ((direction == "up" and low <= stp) or (direction == "down" and high >= stp))
            tgt_hit = (direction == "up" and high >= tgt) or (direction == "down" and low <= tgt)
            if stop_hit and tgt_hit:
                return "miss", d.strftime("%Y-%m-%d"), f"同じ日に損切り{fmt(stp)}と目標{fmt(tgt)}の両方に届いた（順番は日足では不明、損切り扱い）"
            if stop_hit:
                return "miss", d.strftime("%Y-%m-%d"), f"損切り{fmt(stp)}に先に届いた"
            if tgt_hit:
                return "hit", d.strftime("%Y-%m-%d"), f"目標{fmt(tgt)}に届いた（高値{fmt(high)}・安値{fmt(low)}）"
        if deadline_passed:
            if len(window) == 0:
                return "expired", today.isoformat(), "期限までの価格データがない"
            last = float(window["close"].iloc[-1])
            return "miss", deadline.strftime("%Y-%m-%d"), f"期限までに目標{fmt(tgt)}に届かず（期限時点の終値{fmt(last)}）"
        return None

    if direction == "range" and lo is not None and hi is not None:
        for d, bar in window.iterrows():
            c = float(bar["close"])
            if c < lo or c > hi:
                return "miss", d.strftime("%Y-%m-%d"), f"終値{fmt(c)}がレンジ{fmt(lo)}〜{fmt(hi)}の外に出た"
        if deadline_passed:
            if len(window) == 0:
                return "expired", today.isoformat(), "期限までの価格データがない"
            return "hit", deadline.strftime("%Y-%m-%d"), f"期限まで終値がレンジ{fmt(lo)}〜{fmt(hi)}の中にあった"
        return None

    if direction in ("up", "down", "flat") and deadline_passed:
        if len(window) == 0 or base_close is None:
            return "expired", today.isoformat(), "比べる価格データがない"
        last = float(window["close"].iloc[-1])
        ch = last / base_close - 1
        if direction == "flat":
            ok = abs(ch) < FLAT_BAND
        else:
            ok = ch > 0 if direction == "up" else ch < 0
        return ("hit" if ok else "miss"), deadline.strftime("%Y-%m-%d"), f"予想時{fmt(base_close)}→期限{fmt(last)}（{ch*100:+.2f}%）"
    return None


def md_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for r in rows:
        out.append("| " + " | ".join(str(x).replace("|", "／") for x in r) + " |")
    return out


def rate(h: int, m: int) -> str:
    return "-" if h + m == 0 else f"{h / (h + m) * 100:.0f}%"


def write_reports(rows: list[dict], today: date) -> None:
    stamp = datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S+09:00")
    since7 = today - timedelta(days=7)
    since30 = today - timedelta(days=30)

    recent = [r for r in rows if r["status"] in ("hit", "miss", "expired")
              and r["resolved_date"] and date.fromisoformat(r["resolved_date"]) >= since7]
    recent.sort(key=lambda r: r["resolved_date"], reverse=True)
    lines = [f"# 直近7日に決着した予想", "", f"更新: {stamp}", ""]
    lines += md_table(
        ["決着日", "チャンネル", "銘柄", "予想", "結果", "内容", "外れの理由"],
        [[r["resolved_date"], r["channel"], r["market"], r["summary"],
          {"hit": "的中", "miss": "外れ", "expired": "期限切れ"}[r["status"]], r["result"], r["miss_reason"]]
         for r in recent],
    )
    (DATA / "judged_recent.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    open_rows = [r for r in rows if r["status"] == OPEN]
    open_rows.sort(key=lambda r: (r["deadline"] or "9999", r["channel"]))
    lines = [f"# 決着していない予想（{len(open_rows)}件）", "", f"更新: {stamp}", ""]
    lines += md_table(
        ["id", "予想日", "期限", "チャンネル", "銘柄", "方向", "目標", "損切り", "レンジ", "要約", "Claude判定"],
        [[r["id"], r["made_date"], r["deadline"], r["channel"], r["market"], r["direction"], r["target"],
          r["stop"], (f"{r['range_low']}〜{r['range_high']}" if r["range_low"] else ""), r["summary"],
          "要" if r["needs_claude"] == "1" else ""] for r in open_rows],
    )
    (DATA / "open_predictions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    stats: dict[str, dict] = {}
    for r in rows:
        ch = r["channel"].strip() or "(不明)"
        s = stats.setdefault(ch, {"hit": 0, "miss": 0, "expired": 0, "open": 0, "hit30": 0, "miss30": 0,
                                  "markets": {}, "reasons": {}, "last": ""})
        st = r["status"]
        if st in s:
            s[st] += 1
        if st in ("hit", "miss") and r["resolved_date"] and date.fromisoformat(r["resolved_date"]) >= since30:
            s[st + "30"] += 1
        if st in ("hit", "miss"):
            mk = s["markets"].setdefault(r["market"], [0, 0])
            mk[0 if st == "hit" else 1] += 1
        if st == "miss" and r["miss_reason"]:
            s["reasons"][r["miss_reason"]] = s["reasons"].get(r["miss_reason"], 0) + 1
        s["last"] = max(s["last"], r["made_date"])
    ordered = sorted(stats.items(), key=lambda kv: (-(kv[1]["hit"] + kv[1]["miss"]), kv[0]))
    lines = ["# 解説者ごとの成績", "", f"更新: {stamp}",
             "", "的中率は決着した予想（的中＋外れ）に対する割合。10件未満は参考値。", ""]
    lines += md_table(
        ["チャンネル", "通算 的中/外れ", "通算 的中率", "直近30日 的中/外れ", "直近30日 的中率", "期限切れ", "未決着", "銘柄別（的中-外れ）", "外れの理由", "最終予想日"],
        [[ch, f"{s['hit']}/{s['miss']}", rate(s["hit"], s["miss"]) + ("（参考）" if s["hit"] + s["miss"] < 10 else ""),
          f"{s['hit30']}/{s['miss30']}", rate(s["hit30"], s["miss30"]), s["expired"], s["open"],
          "、".join(f"{k} {v[0]}-{v[1]}" for k, v in sorted(s["markets"].items())),
          "、".join(f"{k}×{v}" for k, v in sorted(s["reasons"].items(), key=lambda x: -x[1])), s["last"]]
         for ch, s in ordered],
    )
    (DATA / "channel_stats.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    today = today_jst()
    rows = load_ledger()
    changed = 0
    for r in rows:
        if r["status"] not in ("", OPEN):
            continue
        r["status"] = OPEN
        verdict = judge(r, today)
        if verdict is None:
            market = r["market"].strip().upper()
            if market in ("", "OTHER") or r["direction"].strip().lower() in ("", "none"):
                r["needs_claude"] = "1"
            continue
        r["status"], r["resolved_date"], r["result"] = verdict
        r["judged_by"] = "script"
        changed += 1
    save_ledger(rows)
    write_reports(rows, today)
    print(f"judged {changed}, open {sum(1 for r in rows if r['status'] == OPEN)}, total {len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
