"""管理者向け統計の時系列を組み立てる（docs/plans/admin_stats_plan_2026-12-06.md 14.3）。

- stats_daily（日）・stats_hourly（時間。90日）から、指標・期間・粒度・内訳・絞り込みを指定して読む。
- 内訳のキーは SQL の中で dims から取り出して GROUP BY する（req.count の約1,900通りの内訳も DB の中でまとめる）。
- 週・月にまとめるときは、指標の種類（stats_registry の kind）に従う。計算で出す指標（calc.*）もここで作る。
- 結果は Redis に60秒キャッシュする。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
from collections import defaultdict
from typing import Any, Iterable

import asyncpg

from app.core.cache import get_redis
from app.core.logger import logger
from app.db.db import acquire_shared_db
from app.services import stats_registry
from app.services.stats_collector import JST, LATENCY_BUCKETS_MS
from app.services.stats_registry import Metric
from app.services.stats_jobs import ACTIVITY_LIVE_START, cutover_complete

ACTIVITY_WINDOWS = {"users.dau": 1, "users.dau_pv": 1, "users.wau": 7, "users.mau": 30}

# 切替日の内訳だけが部分記録。リクエストやページPVの合計は分割しない。
LOG_DIM_TRANSITIONS = {"bot": datetime.date(2025, 7, 29), "platform": datetime.date(2025, 8, 4),
                       "server": datetime.date(2026, 4, 9)}

CACHE_TTL_SECONDS = 60
CACHE_KEY = "stats:q:v3:{}"
OTHER_KEY = "(other)"
TOTAL_KEY = "total"
GRAINS = ("hour", "day", "week", "month")
MAX_TOP = 100
LATENCY_INF_MS = 10000  # 最後の幅（5秒超）の上端の目安
_PERCENTILE_RE = re.compile(r"^p([1-9]\d?)$")


class QueryError(ValueError):
    pass


# ---------- 引数 ----------
def parse_where(text: str | None) -> tuple[tuple[str, str], ...]:
    """「key:value,key:value」を (key, value) の並びにする。"""
    if not text:
        return ()
    out: list[tuple[str, str]] = []
    for part in text.split(","):
        key, sep, value = part.partition(":")
        if not sep or not key.strip():
            raise QueryError(f"絞り込みの形式が正しくありません: {part}")
        out.append((key.strip(), value.strip()))
    return tuple(out)


def _like_value(key: str, value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%;{key}={escaped};%"


def _dim_sql(key: str) -> str:
    # key は定義の一覧にある名前だけ（呼ぶ側で確かめる）なので、そのまま埋め込める
    return f"substring(';' || dims || ';' from ';{key}=([^;]*);')"


def _period_of(day: datetime.date, grain: str) -> datetime.date:
    if grain == "week":
        return day - datetime.timedelta(days=day.weekday())
    if grain == "month":
        return day.replace(day=1)
    return day


def _label(metric: Metric, dim: str | None, value: str) -> str:
    if value == TOTAL_KEY:
        return "合計"
    if value == OTHER_KEY:
        return "その他"
    if not dim:
        return value
    labels = {**stats_registry.VALUE_LABELS.get(dim, {}), **metric.values.get(dim, {})}
    return labels.get(value, value)


# ---------- 読む ----------
async def _fetch(
    db: asyncpg.Connection,
    metric: Metric,
    start: datetime.date,
    end: datetime.date,
    *,
    hourly: bool,
    group_dims: tuple[str, ...],
    where: tuple[tuple[str, str], ...],
) -> list[tuple[Any, tuple[str, ...], float, str]]:
    """(日 or 時間, 内訳の値の並び, 値, 出どころ) の一覧。"""
    for key in group_dims + tuple(k for k, _ in where):
        if key not in metric.dims:
            raise QueryError(f"{metric.key}に内訳「{key}」はありません")
    if hourly:
        table, time_col = "stats_hourly", "hour"
        params: list[Any] = [
            metric.key,
            datetime.datetime.combine(start, datetime.time.min, tzinfo=JST),
            datetime.datetime.combine(end + datetime.timedelta(days=1), datetime.time.min, tzinfo=JST),
        ]
        range_sql = f"{time_col} >= $2 AND {time_col} < $3"
        source_sql = "'live'::text"
    else:
        table, time_col = "stats_daily", "date"
        params = [metric.key, start, end]
        range_sql = f"{time_col} >= $2 AND {time_col} <= $3"
        source_sql = """CASE WHEN bool_or(source = 'estimate') THEN 'estimate'
                             WHEN min(source) <> max(source) THEN 'mixed'
                             ELSE min(source) END"""
    conds = [f"metric = $1", range_sql]
    if metric.key.startswith("log."):
        # 復元値だけを対象にし、実測開始日以降や別の出所は合算しない。
        params[1] = max(start, stats_registry.LOG_START)
        params[2] = min(end, stats_registry.LOG_END)
        conds.append("source = 'log'")
        source_sql = "'log'::text"
    # 内訳なしの行を使うのは、合計の出し方が row で、内訳も絞り込みも指定しないときだけ
    if metric.total == "row" and not group_dims and not where:
        conds.append("dims = ''")
    else:
        conds.append("dims <> ''")
    for key in group_dims:
        conds.append(f"(';' || dims || ';') LIKE '%;{key}=%'")
    for key, value in where:
        params.append(_like_value(key, value))
        conds.append(f"(';' || dims || ';') LIKE ${len(params)} ESCAPE '\\'")
    group_cols = "".join(f", {_dim_sql(k)} AS g{i}" for i, k in enumerate(group_dims))
    group_by = ", ".join(str(i + 1) for i in range(len(group_dims) + 1))
    sql = (
        f"SELECT {time_col} AS t{group_cols}, sum(value) AS v, {source_sql} AS origin FROM {table} "
        f"WHERE {' AND '.join(conds)} GROUP BY {group_by}"
    )
    rows = await db.fetch(sql, *params)
    return [(r["t"], tuple(r[f"g{i}"] or "" for i in range(len(group_dims))), float(r["v"]), r["origin"]) for r in rows]


async def first_date(db: asyncpg.Connection, metric_key: str) -> datetime.date | None:
    if metric_key.startswith("log."):
        return await db.fetchval("""
            SELECT min(date) FROM stats_daily WHERE metric=$1 AND source='log' AND date BETWEEN $2 AND $3
        """, metric_key, stats_registry.LOG_START, stats_registry.LOG_END)
    return await db.fetchval("SELECT min(date) FROM stats_daily WHERE metric = $1", metric_key)


# ---------- まとめる ----------
def _combined_source(sources: Iterable[str]) -> str:
    kinds = set(sources)
    if "estimate" in kinds:
        return "estimate"
    if len(kinds) > 1:
        return "mixed"
    return next(iter(kinds), "db")


def _to_daily_diffs(points: dict[Any, float]) -> dict[Any, float]:
    """累計（統計のリセットからの値）を、前の点との差にする。減っていたらリセットなので、その点は出さない。"""
    out: dict[Any, float] = {}
    prev = None
    for t in sorted(points):
        value = points[t]
        if prev is not None and value >= prev:
            out[t] = value - prev
        prev = value
    return out


def _period_last_day(period: Any, grain: str) -> datetime.date:
    if grain == "hour":
        return period.date()
    if grain == "week":
        return period + datetime.timedelta(days=6)
    if grain == "month":
        return (period.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
    return period


def _period_label(period: Any, hourly: bool) -> str:
    return period.strftime("%Y-%m-%dT%H:00") if hourly else period.isoformat()


def _all_periods(start: datetime.date, end: datetime.date, grain: str) -> list[Any]:
    if grain == "hour":
        out = []
        t = datetime.datetime.combine(start, datetime.time.min)
        stop = datetime.datetime.combine(end + datetime.timedelta(days=1), datetime.time.min)
        while t < stop:
            out.append(t)
            t += datetime.timedelta(hours=1)
        return out
    periods: list[datetime.date] = []
    day = start
    while day <= end:
        p = _period_of(day, grain)
        if not periods or periods[-1] != p:
            periods.append(p)
        day += datetime.timedelta(days=1)
    return periods


def _period_days(start, end, period, grain):
    return (min(end, _period_last_day(period, grain)) - max(start, period)).days + 1


async def _base_series(
    db: asyncpg.Connection,
    metric: Metric,
    start: datetime.date,
    end: datetime.date,
    grain: str,
    by: str | None,
    where: tuple[tuple[str, str], ...],
    partial: set | None = None,
) -> tuple[dict[str, dict[Any, float]], dict[tuple[str, Any], str]]:
    """内訳の値（なしは total）→ 期間 → 値。"""
    hourly = grain == "hour"
    group_dims = (by,) if by else ()
    if metric.kind == "cumulative":
        # 期間初日・初時間の差分も算出できるよう、1日（時間粒度は前日分）前から取得して対象期間だけ残す
        fetch_start = start - datetime.timedelta(days=1)
        rows = await _fetch(db, metric, fetch_start, end, hourly=hourly, group_dims=group_dims, where=where)
        per_group: dict[tuple[str, ...], dict[Any, float]] = defaultdict(dict)
        source_of = {}
        for t, group, value, source in rows:
            per_group[group][t] = per_group[group].get(t, 0.0) + value
            source_of[group, t] = source
        cutoff = datetime.datetime.combine(start, datetime.time.min, tzinfo=JST) if hourly else start
        rows = [
            (t, group, v, source_of[group, t])
            for group, pts in per_group.items()
            for t, v in _to_daily_diffs(pts).items()
            if t >= cutoff
        ]
    else:
        rows = await _fetch(db, metric, start, end, hourly=hourly, group_dims=group_dims, where=where)
    if metric.key == "log.errors" and partial is not None and not by and not where:
        # 応答が観測された日だけ、エラー行がなければ0件。欠測日や不明な内訳は補完しない。
        recorded = {t for t, *_ in rows}
        responses = await _fetch(db, stats_registry.get("log.status_count"), start, end,
                                 hourly=False, group_dims=(), where=())
        rows.extend((t, (), 0.0, source) for t, _, n, source in responses if n and t not in recorded)
    groups = defaultdict(list)
    for t, group, value, source in rows:
        period = t.astimezone(JST).replace(tzinfo=None) if hourly else _period_of(t, grain)
        groups[group[0] if by else TOTAL_KEY, period].append((t, value, source))
    out: dict[str, dict[Any, float]] = {}
    sources = {}
    completed = None
    for (key, period), items in groups.items():
        # 活動指標は欠測と実測開始日の部分記録を集計後も識別する。
        window = ACTIVITY_WINDOWS.get(metric.key)
        if partial is not None and window and not hourly:
            left = max(period, start)
            right = min(_period_last_day(period, grain), end)
            crosses = left - datetime.timedelta(days=window - 1) <= ACTIVITY_LIVE_START <= right
            if crosses and completed is None:
                completed = await cutover_complete(db)
            if len(items) < (right - left).days + 1 or (crosses and not completed):
                partial.add((key, period))
        if partial is not None and metric.key.startswith("log.") and grain != "day":
            if len(items) < _period_days(start, end, period, grain):
                partial.add((key, period))
        if metric.kind == "snapshot":
            # 週・月の断面では最後に記録された日の値と出どころを組で使う。
            _, value, source = max(items)
        else:
            value = sum(v for _, v, _ in items)
            if metric.kind not in ("flow", "cumulative"):
                value /= len(items)
            source = _combined_source(src for _, _, src in items)
        out.setdefault(key, {})[period] = value
        sources[key, period] = source
    return out, sources


def _top(metric: Metric, data: dict[str, dict[Any, float]], top: int) -> dict[str, dict[Any, float]]:
    """内訳が多いときは、期間の合計（スナップショットは最後の値）の大きい順に top 個と「その他」にする。"""
    if len(data) <= top:
        return data

    def weight(points: dict[Any, float]) -> float:
        if metric.kind == "snapshot":
            return abs(points[max(points)])
        return sum(abs(v) for v in points.values())

    ranked = sorted(data, key=lambda k: weight(data[k]), reverse=True)
    kept = {k: data[k] for k in ranked[:top]}
    if metric.kind in ("flow", "snapshot", "cumulative"):
        rest: dict[Any, float] = defaultdict(float)
        for k in ranked[top:]:
            for period, value in data[k].items():
                rest[period] += value
        kept[OTHER_KEY] = dict(rest)
    return kept


def _percentile(counts: dict[str, float], q: float) -> float | None:
    """応答時間の幅（ミリ秒の上端。最後は inf）ごとの数から、分位を直線で補って求める。"""
    bounds = [str(b) for b in LATENCY_BUCKETS_MS] + ["inf"]
    total = sum(counts.get(b, 0.0) for b in bounds)
    if total <= 0:
        return None
    target = q * total
    cum = 0.0
    lower = 0.0
    for b in bounds:
        upper = float(LATENCY_INF_MS if b == "inf" else int(b))
        n = counts.get(b, 0.0)
        if n > 0 and cum + n >= target:
            return lower + (upper - lower) * ((target - cum) / n)
        cum += n
        lower = upper
    return lower


async def _latency_series(
    db: asyncpg.Connection, metric: Metric, start, end, grain, by, where, top, partial
) -> tuple[dict[str, dict[Any, float]], dict[tuple[str, Any], str]]:
    base = stats_registry.get(metric.derive["base"])
    group_key = metric.derive["by"]
    qs = [v for k, v in where if k == "q"] or (["p95"] if by else ["p50", "p95"])
    parsed_qs: list[tuple[str, float]] = []
    for q in qs:
        m = _PERCENTILE_RE.match(q)
        if not m:
            raise QueryError(f"分位の指定が正しくありません: {q}")
        parsed_qs.append((q, int(m.group(1)) / 100))
    other_where = tuple((k, v) for k, v in where if k != "q")
    hourly = grain == "hour"
    group_dims = ((group_key,) if by == group_key else ()) + ("bucket",)
    rows = await _fetch(db, base, start, end, hourly=hourly, group_dims=group_dims, where=other_where)
    counts: dict[str, dict[Any, dict[str, float]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    weights: dict[str, float] = defaultdict(float)
    origins = defaultdict(set)
    observed = defaultdict(set)
    for t, group, value, source in rows:
        period = t.astimezone(JST).replace(tzinfo=None) if hourly else _period_of(t, grain)
        name = group[0] if by == group_key else TOTAL_KEY
        counts[name][period][group[-1]] += value
        weights[name] += value
        origins[name, period].add(source)
        if metric.key.startswith("log.") and grain != "day":
            observed[name, period].add(t)
    names = sorted(counts, key=lambda n: weights[n], reverse=True)[:top] if by == group_key else [TOTAL_KEY]
    out: dict[str, dict[Any, float]] = {}
    sources = {}
    for name in names:
        for q, q_val in parsed_qs:
            key = name if by == group_key else q
            for period, bucket_counts in counts[name].items():
                value = _percentile(bucket_counts, q_val)
                if value is not None:
                    out.setdefault(key, {})[period] = value
                    sources[key, period] = _combined_source(origins[name, period])
                    if observed and len(observed[name, period]) < _period_days(start, end, period, grain):
                        partial.add((key, period))
    return out, sources


async def _ratio_series(
    db: asyncpg.Connection, metric: Metric, start, end, grain, by, where, top, partial
) -> tuple[dict[str, dict[Any, float]], dict[tuple[str, Any], str]]:
    num_metric = stats_registry.get(metric.derive["num"])
    den_metric = stats_registry.get(metric.derive["den"])
    # エラー率の観測範囲は応答数で判定する。エラーのない日には分子の行がない。
    numerator_partial = None if metric.key == "log.error_rate" else partial
    num, sources = await _base_series(db, num_metric, start, end, grain, by, where, numerator_partial)
    den, den_sources = await _base_series(db, den_metric, start, end, grain, by, where, partial)
    out: dict[str, dict[Any, float]] = {}
    for key, points in _top(den_metric, den, top).items():
        if key == OTHER_KEY:
            continue  # 「その他」の割合は分子を同じようにまとめないと出せないので出さない
        for period, d in points.items():
            # DAUとMAUで観測日が違う期間を割り算しない。
            if metric.key == "calc.dau_mau" and (
                period not in num.get(key, {}) or (grain != "day" and (key, period) in partial)
            ):
                continue
            if d:
                out.setdefault(key, {})[period] = num.get(key, {}).get(period, 0.0) / d * 100
                den_source = den_sources[key, period]
                sources[key, period] = _combined_source((sources.get((key, period), den_source), den_source))
    return out, sources


# ---------- 出口 ----------
async def series(
    db: asyncpg.Connection,
    metric_key: str,
    start: datetime.date,
    end: datetime.date,
    *,
    grain: str = "day",
    by: str | None = None,
    where: tuple[tuple[str, str], ...] = (),
    top: int = 10,
) -> dict[str, Any]:
    metric = stats_registry.get(metric_key)
    if metric is None:
        raise QueryError(f"指標が見つかりません: {metric_key}")
    if grain not in GRAINS:
        raise QueryError(f"粒度の指定が正しくありません: {grain}")
    if grain == "hour" and not metric.hourly:
        raise QueryError(f"{metric_key}には1時間ごとのデータがありません")
    if start > end:
        raise QueryError("開始日は終了日以前を指定してください")
    top = max(1, min(int(top or 10), MAX_TOP))
    if by == "":
        by = None
    if by and by not in metric.dims:
        raise QueryError(f"{metric_key}に内訳「{by}」はありません")
    if metric.total == "none" and not by and not where and metric.dims and not metric.derive:
        by = metric.dims[0]  # 足せない指標は、最初の内訳ごとに出す

    partial = set()
    if metric.derive and metric.derive["op"] == "latency":
        data, sources = await _latency_series(db, metric, start, end, grain, by, where, top, partial)
        group_dim = by or "q"
    elif metric.derive:
        data, sources = await _ratio_series(db, metric, start, end, grain, by, where, top, partial)
        group_dim = by
    else:
        data, sources = await _base_series(db, metric, start, end, grain, by, where, partial)
        data = _top(metric, data, top)
        if OTHER_KEY in data:
            rest = defaultdict(set)
            for (key, period), source in sources.items():
                if key not in data:
                    rest[period].add(source)
                    if (key, period) in partial:
                        partial.add((OTHER_KEY, period))
            for period, origins in rest.items():
                sources[OTHER_KEY, period] = _combined_source(origins)
        group_dim = by

    if metric.derive and metric.derive["op"] == "ratio":
        first = await first_date(db, metric.derive["den"])
    elif metric.derive:
        first = await first_date(db, metric.derive["base"])
    else:
        first = await first_date(db, metric.key)

    periods = _all_periods(start, end, grain)
    hourly = grain == "hour"
    if metric.key.startswith("log."):
        for dim in {by, *(k for k, _ in where)}:
            change = LOG_DIM_TRANSITIONS.get(dim)
            if change and start <= change <= end:
                partial.update((k, _period_of(change, grain)) for k in data)
    elif by and metric.key not in ACTIVITY_WINDOWS:
        data = {k: v for k, v in data.items() if any(x for x in v.values())}
    latest = max((p for points in data.values() for p in points), default=None)
    # 件数（flow）は、記録が始まった後で行の無い期間を 0 にする（毎時のカウンターは、起きなかった時間に行を書かない）
    fill_zero = (metric.kind == "flow" and not metric.derive and first is not None
                 and metric.key not in ACTIVITY_WINDOWS and not metric.key.startswith("log."))
    series_out = []
    order = sorted(data, key=lambda k: (k == OTHER_KEY, -sum(abs(v) for v in data[k].values())))
    for key in order:
        points = []
        for period in periods:
            value = data[key].get(period)
            source = sources.get((key, period), "db")
            if value is None and fill_zero and latest is not None and period <= latest and _period_last_day(period, grain) >= first:
                value, source = 0.0, "fill"  # 記録が始まった後で、起きなかった期間
            if value is None:
                points.append([_period_label(period, hourly), None, None])
            else:
                points.append([_period_label(period, hourly), round(value, 4), source])
        item = {"key": key, "label": _label(metric, group_dim, key), "points": points}
        incomplete = [_period_label(p, hourly) for p in periods if p in data[key] and (key, p) in partial]
        if incomplete:
            item["partial"] = incomplete
        series_out.append(item)
    return {
        "metric": metric.key, "label": metric.label, "unit": metric.unit, "kind": metric.kind, "grain": grain,
        "from": start.isoformat(), "to": end.isoformat(), "by": by, "where": [list(w) for w in where],
        "first": first.isoformat() if first else None,
        "latest": _period_label(latest, hourly) if latest is not None else None, "series": series_out,
    }


def _cache_key(parts: dict[str, Any]) -> str:
    return CACHE_KEY.format(hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest())


async def get_cached_series(metric_key: str, start, end, **kw) -> dict[str, Any] | None:
    """Redisキャッシュから時系列を取得する（ミス時・Redis不可時は None）。"""
    key = _cache_key({"m": metric_key, "s": start, "e": end, **{k: v for k, v in kw.items()}})
    r = get_redis()
    if r is None:
        return None
    try:
        raw = await r.get(key)
        if raw:
            return json.loads(raw)
    except Exception as e:
        logger.warning(f"統計時系列キャッシュの読み込みに失敗しました: {e}")
    return None


async def set_cached_series(result: dict[str, Any], metric_key: str, start, end, **kw) -> None:
    """時系列をRedisに60秒キャッシュする。"""
    key = _cache_key({"m": metric_key, "s": start, "e": end, **{k: v for k, v in kw.items()}})
    r = get_redis()
    if r is None:
        return
    try:
        await r.set(key, json.dumps(result, ensure_ascii=False), ex=CACHE_TTL_SECONDS)
    except Exception as e:
        logger.warning(f"統計時系列キャッシュの書き込みに失敗しました: {e}")


async def cached_series(db: asyncpg.Connection | None, metric_key: str, start, end, **kw) -> dict[str, Any]:
    """series を60秒キャッシュする（キャッシュヒット時はDB接続を使用しない）。"""
    cached = await get_cached_series(metric_key, start, end, **kw)
    if cached is not None:
        return cached
    if db is None:
        async with acquire_shared_db() as conn:
            result = await series(conn, metric_key, start, end, **kw)
    else:
        result = await series(db, metric_key, start, end, **kw)
    await set_cached_series(result, metric_key, start, end, **kw)
    return result


async def cached_series_batch(
    metric_keys: list[str], start, end, **kw
) -> list[dict[str, Any]]:
    """複数指標をキャッシュ優先で取得し、キャッシュミス分のみ1本のDB接続でまとめて取得する。"""
    results: list[dict[str, Any] | None] = [None] * len(metric_keys)
    misses: list[tuple[int, str]] = []
    for idx, metric_key in enumerate(metric_keys):
        cached = await get_cached_series(metric_key, start, end, **kw)
        if cached is not None:
            results[idx] = cached
        else:
            misses.append((idx, metric_key))
    if misses:
        async with acquire_shared_db() as conn:
            for idx, metric_key in misses:
                res = await series(conn, metric_key, start, end, **kw)
                results[idx] = res
                await set_cached_series(res, metric_key, start, end, **kw)
    return [r for r in results if r is not None]


def to_csv(results: list[dict[str, Any]]) -> str:
    lines = ["period,metric,group,value,source,partial"]
    for result in results:
        for s in result["series"]:
            incomplete = set(s.get("partial", ()))
            for period, value, source in s["points"]:
                if value is None:
                    continue
                group = str(s["key"]).replace('"', '""')
                lines.append(f'{period},{result["metric"]},"{group}",{value},{source},{int(period in incomplete)}')
    return "\n".join(lines) + "\n"


async def annotations(db: asyncpg.Connection, start: datetime.date, end: datetime.date) -> list[dict[str, Any]]:
    lo = datetime.datetime.combine(start, datetime.time.min, tzinfo=JST)
    hi = datetime.datetime.combine(end + datetime.timedelta(days=1), datetime.time.min, tzinfo=JST)
    rows = await db.fetch(
        """
        SELECT id, start_at, end_at, kind, title, detail, source, ref FROM stats_annotations
        WHERE start_at < $2 AND COALESCE(end_at, start_at) >= $1 ORDER BY start_at
        """,
        lo, hi,
    )
    fmt = lambda t: t.astimezone(JST).strftime("%Y-%m-%dT%H:%M") if t else None  # noqa: E731
    return [
        {"id": r["id"], "start": fmt(r["start_at"]), "end": fmt(r["end_at"]), "kind": r["kind"], "title": r["title"],
         "detail": r["detail"], "source": r["source"], "ref": r["ref"]}
        for r in rows
    ]


# ---------- 注釈を足す・直す・消す（手で足したものだけ） ----------
ANNOTATION_KINDS = ("game_update", "outage", "config", "notice", "campaign", "release", "deploy", "tournament", "other")


def _parse_jst_minute(text: str | None) -> datetime.datetime | None:
    if not text:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text, fmt).replace(tzinfo=JST)
        except ValueError:
            continue
    raise QueryError(f"日時の形式が正しくありません（YYYY-MM-DD HH:MM）: {text}")


async def save_annotation(db: asyncpg.Connection, data: dict[str, Any], user_id: int | None) -> dict[str, Any]:
    """注釈を足す（id なし）か直す（id あり。手で足したものだけ）。保存した注釈を返す。"""
    kind = str(data.get("kind") or "")
    title = str(data.get("title") or "").strip()
    detail = str(data.get("detail") or "").strip() or None
    if kind not in ANNOTATION_KINDS:
        raise QueryError("種類の指定が正しくありません")
    if not title:
        raise QueryError("タイトルを入力してください")
    if len(title) > 200 or (detail and len(detail) > 2000):
        raise QueryError("タイトルは200文字、詳細は2000文字までです")
    start = _parse_jst_minute(data.get("start"))
    if start is None:
        raise QueryError("開始日時を入力してください")
    end = _parse_jst_minute(data.get("end"))
    if end is not None and end < start:
        raise QueryError("終了日時は開始日時以降を指定してください")
    annotation_id = data.get("id")
    if annotation_id is not None and annotation_id != "":
        try:
            aid = int(annotation_id)
        except (TypeError, ValueError) as e:
            raise QueryError("注釈IDの形式が正しくありません") from e
        row = await db.fetchrow(
            """
            UPDATE stats_annotations SET kind = $2, title = $3, detail = $4, start_at = $5, end_at = $6
            WHERE id = $1 AND source = 'manual' RETURNING id
            """,
            aid, kind, title, detail, start, end,
        )
        if row is None:
            raise QueryError("編集可能な注釈が見つかりません（自動記録された注釈は編集できません）")
    else:
        row = await db.fetchrow(
            """
            INSERT INTO stats_annotations (start_at, end_at, kind, title, detail, source, created_by)
            VALUES ($1, $2, $3, $4, $5, 'manual', $6) RETURNING id
            """,
            start, end, kind, title, detail, user_id,
        )
    return {"id": row["id"], "kind": kind, "title": title, "start": start.strftime("%Y-%m-%dT%H:%M"),
            "end": end.strftime("%Y-%m-%dT%H:%M") if end else None}


async def delete_annotation(db: asyncpg.Connection, annotation_id: int) -> dict[str, Any]:
    row = await db.fetchrow(
        "DELETE FROM stats_annotations WHERE id = $1 AND source = 'manual' RETURNING id, kind, title", annotation_id
    )
    if row is None:
        raise QueryError("削除可能な注釈が見つかりません（自動記録された注釈は削除できません）")
    return dict(row)
