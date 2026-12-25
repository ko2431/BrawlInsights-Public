"""分布ページ（ガチバトルランク分布・プレイヤー各種データ分布）のグラフのデータ。

日次集計が保存した値ごとの人数（player_metric_thresholds.counts_json）から、棒の高さ・割合だけを作る。人数は画面に渡さない。
集計は1日1回なので、作ったものは更新時刻が変わるまでプロセス内で使い回す。検討メモは docs/plans/distribution_graph_plan_2026-12-25.md。
"""
import math
from typing import Any

import asyncpg

from app.core.logger import logger
from app.services.rating_service import RATING_GRADE_RANGES, build_percent_steps, format_percent_key

PERCENTS = build_percent_steps()
# 等級ごとの上位%の上限（SS から順）
GRADES = [(grade, max_percent) for grade, _, max_percent in RATING_GRADE_RANGES]
_PERCENT_KEYS = [format_percent_key(p) for p in PERCENTS]

# ガチバトルランク分布の画面での名前 → 指標
RANKED_GRAPH_METRICS = {"highest": "ranked_highest_score", "current": "ranked_current_score"}

MAX_BARS = 80
# 右端に入れる上位%。これより上のごく少数の人は、棒が潰れないよう右端の外にする
END_PERCENT = 0.05
# 棒1本にまとめる刻みの数。画面の目盛りと合いやすいものだけ
_MERGES = (1, 2, 4, 5, 10, 20, 25, 40, 50, 100, 200, 600)
_FLOAT_METRICS = ("average_highest_trophies", "average_current_trophies", "average_power")
# 0 から始まらない指標の左端
_STARTS = {"average_power": 1}

# {指標: (更新時刻, グラフのデータ)}
_cache: dict[str, tuple[str, dict[str, Any] | None]] = {}


def _targets(metric_key: str, thresholds: dict[str, Any]) -> list[int | float]:
    """上位%ごとの目標値。整数の指標は切り上げても、目標以上かどうかの判定は変わらない。"""
    scale = 100 if metric_key in _FLOAT_METRICS else 1
    values = (math.ceil(round(float(thresholds.get(key) or 0) * scale, 6)) for key in _PERCENT_KEYS)
    return [v / scale if scale > 1 else v for v in values]


def _rank_graph(counts: dict[str, Any]) -> dict[str, Any]:
    """ランクの節目がある指標。shares は「ランクなし」、1つ目のランク、…の順の割合（%）。"""
    cuts, splits = counts["cuts"], counts["splits"]
    people = [counts["none"]] + [sum(counts["counts"][i * splits:(i + 1) * splits]) for i in range(len(cuts))]
    total = sum(people) or 1
    return {"type": "rank", "cuts": cuts, "discrete": splits == 1, "shares": [round(n / total * 100, 3) for n in people]}


def _value_graph(metric_key: str, counts: dict[str, Any], targets: list[int | float]) -> dict[str, Any]:
    """節目のない指標。bins は棒の高さ（0〜1000）で、0 や上限の値の山で他がつぶれないよう平方根にする。"""
    base, people = counts["step"], counts["counts"]
    start = _STARTS.get(metric_key, 0)
    first = round(start / base)
    if start:
        size = len(people) - first  # 上限のある指標は、最後の値まで出す
    else:
        size = math.floor(targets[PERCENTS.index(END_PERCENT)] / base) + 1
    size = max(size, 5)
    merge = next(m for m in _MERGES if size / m <= MAX_BARS)
    bars = math.ceil(size / merge)
    sums = [sum(people[first + i * merge:first + (i + 1) * merge]) for i in range(bars)]
    sums[0] += counts["none"]
    peak = math.sqrt(max(sums)) or 1
    return {
        "type": "value",
        "start": start,
        "step": round(base * merge, 6),
        "end": round(start + bars * merge * base, 6),
        "bins": [round(math.sqrt(n) / peak * 1000) for n in sums],
        "zero_bar": base * merge == 1 and start == 0,  # 左端の棒が「0の人」だけか
    }


def build_graph(metric_key: str, counts: dict[str, Any] | None, thresholds: dict[str, Any] | None) -> dict[str, Any] | None:
    if not counts or not thresholds:
        return None
    targets = _targets(metric_key, thresholds)
    graph = _rank_graph(counts) if "cuts" in counts else _value_graph(metric_key, counts, targets)
    graph["targets"] = targets
    return graph


async def attach_graphs(db: asyncpg.Connection, distribution: dict[str, Any], metric_keys: dict[str, str] | None = None) -> None:
    """distribution の各項目に graph を付ける。まだ人数の集計がない・読めないときは None（画面はグラフを出さない）。

    metric_keys は distribution の項目名と指標の対応（同じ名前なら省略）。
    """
    wanted = {slot: (metric_keys or {}).get(slot, slot) for slot, item in distribution.items() if item and item.get("available")}
    stale = [key for slot, key in wanted.items() if _cache.get(key, ("",))[0] != distribution[slot].get("updated_at")]
    if stale:
        try:
            # 目標値と人数は同じ回の集計でそろえるため、目標値も Redis ではなく同じ行から読む
            rows = await db.fetch(
                "SELECT metric_key, updated_at, thresholds_json, counts_json FROM player_metric_thresholds WHERE metric_key = ANY($1)", stale)
            for row in rows:
                _cache[row["metric_key"]] = (row["updated_at"].isoformat(), build_graph(row["metric_key"], row["counts_json"], row["thresholds_json"]))
        except Exception as e:
            logger.warning(f"分布のグラフのデータを読み込めませんでした: {e}", exc_info=True)
    for item in distribution.values():
        if item:
            item["graph"] = None
    for slot, key in wanted.items():
        distribution[slot]["graph"] = _cache.get(key, ("", None))[1]
