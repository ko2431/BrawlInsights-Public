"""管理者向け統計のカウンター（docs/plans/admin_stats_plan_2026-12-06.md 10.2）。

数え方は3段:
1. リクエストや処理の中では incr()・gauge() でプロセスのメモリの数に足すだけ（I/O なし・例外を出さない）。
2. 各プロセス（Web・worker・画像生成ワーカー）が60秒ごとに、たまった分を Redis の1時間ごとのハッシュへ
   1回のパイプラインで送る（start_stats_flusher）。
3. worker の stats_rollup が1時間ごとに、終わった時間のハッシュを取り出して stats_hourly・stats_daily に足す（rollup）。

Redis のキー（親の Redis はメモリが厳しいので小さく保ち、DB に移したら消す）:
- stats:c:{UTCのYYYYMMDDHH}  … カウンター。フィールドは「指標|内訳」、値は HINCRBYFLOAT で足す
- stats:g:{UTCのYYYYMMDDHH}  … ゲージ（その時点の値）。HSET で上書き
- stats:hours               … まだ DB に移していない時間の一覧
"""
from __future__ import annotations

import asyncio
import datetime
import random
import time
import uuid
from typing import Any, Iterable

import asyncpg

from app.core.cache import get_redis, is_transient_redis_error, log_transient_redis_warning
from app.core.logger import logger

JST = datetime.timezone(datetime.timedelta(hours=9))

FLUSH_SECONDS = 60
KEY_TTL_SECONDS = 3 * 24 * 60 * 60   # worker が止まっていても Redis に残り続けないように
MAX_KEYS_PER_HOUR = 8000             # 1プロセス・1時間でためる「指標×内訳」の上限。超えた分は (other) にまとめる
MAX_PENDING_KEYS = 60000             # Redis に送れないときにメモリへ戻しておく上限
ROLLUP_GRACE_SECONDS = 3 * 60        # 時間が終わってから、各プロセスの最後の送信を待つ時間
HOURLY_RETENTION_DAYS = 90

OTHER = "(other)"
NONE = "(none)"

COUNTER_KEY = "stats:c:{}"
GAUGE_KEY = "stats:g:{}"
HOURS_KEY = "stats:hours"

# (時間の通し番号, 指標, 内訳) → 値
_counters: dict[tuple[int, str, str], float] = {}
_gauges: dict[tuple[int, str, str], float] = {}
_seen_per_hour: dict[int, set[tuple[str, str]]] = {}  # 1時間の中で見た「指標×内訳」（送った後も覚えておく）
_flush_task: asyncio.Task | None = None
_flush_lock = asyncio.Lock()


# ---------- 内訳の文字列 ----------
def clean_value(value: Any) -> str:
    """内訳の値を、区切りの文字を含まない短い文字列にする。"""
    if value is None:
        return NONE
    text = str(value)
    if not text:
        return NONE
    if ";" in text or "=" in text or "|" in text:
        text = text.replace(";", "_").replace("=", "_").replace("|", "_")
    return text[:80]


def dims_key(dims: dict[str, Any] | None) -> str:
    """内訳を「key=value」をキーの名前順に「;」でつないだ文字列にする（内訳なしは ''）。"""
    if not dims:
        return ""
    return ";".join(f"{k}={clean_value(v)}" for k, v in sorted(dims.items()))


def parse_dims(text: str) -> dict[str, str]:
    """dims_key の逆。"""
    if not text:
        return {}
    out: dict[str, str] = {}
    for part in text.split(";"):
        key, _, value = part.partition("=")
        out[key] = value
    return out


def hour_label(hour_index: int) -> str:
    """時間の通し番号（UNIX 時刻 // 3600）を Redis のキーに使う 'YYYYMMDDHH'（UTC）にする。"""
    return datetime.datetime.fromtimestamp(hour_index * 3600, tz=datetime.timezone.utc).strftime("%Y%m%d%H")


def hour_from_label(label: str) -> datetime.datetime:
    return datetime.datetime.strptime(label, "%Y%m%d%H").replace(tzinfo=datetime.timezone.utc)


def jst_date_of(moment: datetime.datetime) -> datetime.date:
    return moment.astimezone(JST).date()


# ---------- 数える（同期・I/O なし） ----------
def _slot(store: dict, hour: int, metric: str, dims: str) -> tuple[int, str, str]:
    key = (hour, metric, dims)
    if key in store:
        return key
    seen = _seen_per_hour.get(hour)
    if seen is None:
        seen = _seen_per_hour[hour] = set()
    pair = (metric, dims)
    if pair in seen:
        return key
    if len(seen) >= MAX_KEYS_PER_HOUR:
        return (hour, metric, OTHER)
    seen.add(pair)
    return key


def incr_raw(metric: str, dims: str = "", value: float = 1.0) -> None:
    """内訳の文字列を自分で作る版（ミドルウェアなど、呼ばれる回数の多い場所用）。dims は dims_key と同じ形にすること。"""
    try:
        hour = int(time.time()) // 3600
        key = _slot(_counters, hour, metric, dims)
        _counters[key] = _counters.get(key, 0.0) + value
    except Exception:
        pass


def incr(metric: str, value: float = 1.0, **dims: Any) -> None:
    """カウンターに足す。例: incr("token.in", 5, reason="daily_login")"""
    try:
        incr_raw(metric, dims_key(dims), float(value))
    except Exception:
        pass


def gauge(metric: str, value: float, **dims: Any) -> None:
    """その時点の値を記録する（同じ時間の中では最後の値が残る）。"""
    try:
        hour = int(time.time()) // 3600
        key = _slot(_gauges, hour, metric, dims_key(dims))
        _gauges[key] = float(value)
    except Exception:
        pass


# ---------- Redis へ送る ----------
def _restore(counters: dict, gauges: dict) -> None:
    """送れなかった分をメモリへ戻す（次の送信で送る）。多すぎるときは捨てる。"""
    if len(_counters) + len(counters) > MAX_PENDING_KEYS:
        logger.warning(f"統計カウンターをRedisへ送信できない状態が続いているため、{len(counters)}件を破棄します")
        return
    for key, value in counters.items():
        _counters[key] = _counters.get(key, 0.0) + value
    for key, value in gauges.items():
        _gauges.setdefault(key, value)


async def flush() -> None:
    """たまった分を Redis へ送る。失敗したらメモリへ戻す。"""
    global _counters, _gauges, _seen_per_hour
    async with _flush_lock:
        if not _counters and not _gauges:
            return
        counters, gauges = _counters, _gauges
        _counters, _gauges = {}, {}
        current_hour = int(time.time()) // 3600
        _seen_per_hour = {h: seen for h, seen in _seen_per_hour.items() if h >= current_hour}
        r = get_redis()
        if r is None:
            _restore(counters, gauges)
            return
        try:
            labels: set[str] = set()
            async with r.pipeline(transaction=False) as pipe:
                for (hour, metric, dims), value in counters.items():
                    label = hour_label(hour)
                    labels.add(label)
                    pipe.hincrbyfloat(COUNTER_KEY.format(label), f"{metric}|{dims}", value)
                for (hour, metric, dims), value in gauges.items():
                    label = hour_label(hour)
                    labels.add(label)
                    pipe.hset(GAUGE_KEY.format(label), f"{metric}|{dims}", repr(value))
                for label in labels:
                    pipe.expire(COUNTER_KEY.format(label), KEY_TTL_SECONDS)
                    pipe.expire(GAUGE_KEY.format(label), KEY_TTL_SECONDS)
                    pipe.sadd(HOURS_KEY, label)
                await pipe.execute()
        except Exception as e:
            _restore(counters, gauges)
            if is_transient_redis_error(e):
                log_transient_redis_warning(f"統計のカウンターを Redis に送れませんでした（次の回で送ります）: {e}")
            else:
                logger.error(f"統計カウンターのRedis送信中にエラーが発生しました: {e}", exc_info=True)


_host_hour_checked = -1


async def _maybe_record_host_gauges() -> None:
    """このサーバーの状態（load average・メモリ・ディスク）を1時間に1回だけ記録する。
    同じサーバーの複数のプロセスのうち、Redis の SET NX を取れた1つだけが記録する。"""
    global _host_hour_checked
    hour = int(time.time()) // 3600
    if hour == _host_hour_checked:
        return
    _host_hour_checked = hour
    r = get_redis()
    if r is None:
        return
    from app.core.config import settings
    server = clean_value(settings.SERVER_NAME or "Main")
    try:
        if not await r.set(f"stats:host_lock:{server}:{hour}", b"1", nx=True, ex=2 * 3600):
            return
    except Exception:
        return
    from app.services.stats_jobs import record_host_gauges  # stats_jobs はこのモジュールを読むので、ここで読む
    record_host_gauges()


async def _flush_loop() -> None:
    # プロセスがそろって同じ瞬間に送らないよう、最初だけずらす
    await asyncio.sleep(random.uniform(5, FLUSH_SECONDS))
    while True:
        try:
            await _maybe_record_host_gauges()
        except Exception as e:
            logger.debug(f"サーバー状態の記録に失敗しました: {e}")
        await flush()
        await _flush_feature_usage()
        await asyncio.sleep(FLUSH_SECONDS)


async def _flush_feature_usage() -> None:
    """使った機能の記録（ミッションの出し分け用）も、同じ周期で Redis へ送る。"""
    from app.services import feature_usage  # feature_usage がこのモジュールを読み込むため、ここで読み込む
    await feature_usage.flush()


async def start_stats_flusher() -> None:
    """送信のループを始める（各プロセスの起動時に1回）。"""
    global _flush_task
    if _flush_task is not None and not _flush_task.done():
        return
    _flush_task = asyncio.create_task(_flush_loop(), name="StatsFlusher")


async def stop_stats_flusher() -> None:
    """送信のループを止め、残りを送る（各プロセスの終了時。Redis を閉じる前に呼ぶ）。"""
    global _flush_task
    task = _flush_task
    _flush_task = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
    try:
        await asyncio.wait_for(flush(), timeout=5.0)
    except Exception as e:
        logger.warning(f"終了時の統計カウンター送信に失敗しました: {e}")
    try:
        await asyncio.wait_for(_flush_feature_usage(), timeout=5.0)
    except Exception as e:
        logger.warning(f"終了時の使った機能の記録の送信に失敗しました: {e}")


# ---------- DB に書く ----------
def _decode(raw: dict) -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = {}
    for field, value in (raw or {}).items():
        if isinstance(field, bytes):
            field = field.decode("utf-8", "replace")
        if isinstance(value, bytes):
            value = value.decode()
        metric, _, dims = field.partition("|")
        try:
            out[(metric, dims)] = float(value)
        except (TypeError, ValueError):
            continue
    return out


def _arrays(items: dict[tuple[str, str], float]) -> tuple[list[str], list[str], list[float]]:
    metrics, dims, values = [], [], []
    for (metric, dim), value in items.items():
        metrics.append(metric)
        dims.append(dim)
        values.append(value)
    return metrics, dims, values


async def write_hour(
    db: asyncpg.Connection,
    hour: datetime.datetime,
    counters: dict[tuple[str, str], float],
    gauges: dict[tuple[str, str], float],
) -> None:
    """1時間ぶんを stats_hourly と stats_daily（JST の日）に書く。カウンターは足し、ゲージは上書きする。"""
    day = jst_date_of(hour)
    async with db.transaction():
        if counters:
            m, d, v = _arrays(counters)
            await db.execute(
                """
                INSERT INTO stats_hourly (hour, metric, dims, value)
                SELECT $1, t.m, t.d, t.v FROM unnest($2::text[], $3::text[], $4::float8[]) AS t(m, d, v)
                ON CONFLICT (hour, metric, dims) DO UPDATE SET value = stats_hourly.value + EXCLUDED.value
                """,
                hour, m, d, v,
            )
            await db.execute(
                """
                INSERT INTO stats_daily (date, metric, dims, value, source, updated_at)
                SELECT $1, t.m, t.d, t.v, 'live', now() FROM unnest($2::text[], $3::text[], $4::float8[]) AS t(m, d, v)
                ON CONFLICT (date, metric, dims) DO UPDATE
                    SET value = stats_daily.value + EXCLUDED.value, updated_at = now()
                """,
                day, m, d, v,
            )
        if gauges:
            m, d, v = _arrays(gauges)
            await db.execute(
                """
                INSERT INTO stats_hourly (hour, metric, dims, value)
                SELECT $1, t.m, t.d, t.v FROM unnest($2::text[], $3::text[], $4::float8[]) AS t(m, d, v)
                ON CONFLICT (hour, metric, dims) DO UPDATE SET value = EXCLUDED.value
                """,
                hour, m, d, v,
            )
            # 日ごとの値は、その日の最後の時間の値（古い時間から順に書くので上書きでよい）
            await db.execute(
                """
                INSERT INTO stats_daily (date, metric, dims, value, source, updated_at)
                SELECT $1, t.m, t.d, t.v, 'live', now() FROM unnest($2::text[], $3::text[], $4::float8[]) AS t(m, d, v)
                ON CONFLICT (date, metric, dims) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
                """,
                day, m, d, v,
            )


async def set_daily(
    db: asyncpg.Connection,
    day: datetime.date,
    rows: Iterable[tuple[str, dict[str, Any] | str, float]],
    *,
    source: str = "live",
) -> int:
    """断面などの日ごとの値を上書きで書く。rows は (指標, 内訳(dict か dims_key の文字列), 値)。"""
    m: list[str] = []
    d: list[str] = []
    v: list[float] = []
    for metric, dims, value in rows:
        if value is None:
            continue
        m.append(metric)
        d.append(dims if isinstance(dims, str) else dims_key(dims))
        v.append(float(value))
    if not m:
        return 0
    # 追い実行の推計で実測を、手動の旧統計コピーで直接記録した値を上書きしない。
    status = await db.execute(
        """
        INSERT INTO stats_daily (date, metric, dims, value, source, updated_at)
        SELECT $1, t.m, t.d, t.v, $5, now() FROM unnest($2::text[], $3::text[], $4::float8[]) AS t(m, d, v)
        ON CONFLICT (date, metric, dims) DO UPDATE
            SET value = EXCLUDED.value, source = EXCLUDED.source, updated_at = now()
        WHERE EXCLUDED.source = 'live' OR stats_daily.source = EXCLUDED.source
           OR (EXCLUDED.source = 'estimate' AND stats_daily.source = 'db')
        """,
        day, m, d, v, source,
    )
    return int(status.split()[-1])


# ---------- Redis からの取り分け（途中で止まっても、続きから・二重にならずに書く） ----------
BATCH_TTL_SECONDS = 7 * 24 * 60 * 60   # 書けないまま残ったまとまりも、いずれは消えるように
BATCHES_RETENTION_DAYS = 14
ROLLUP_PENDING_KEY = "stats:batches"


def _text(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


async def claim_batch(
    r: Any,
    keys: list[str],
    *,
    pending_key: str,
    name: str,
    also_srem: tuple[str, str] | None = None,
) -> str | None:
    """keys のうちあるものを「元のキー#まとまりの名前」に RENAME して取り分ける（その後の書き込みは元のキーに新しくたまる）。

    取り分けたキーの一覧は「{pending_key}:{名前}」のセットに、名前は pending_key のセットに載せる。
    DB に書き終えるまで Redis に残すので（finish_batch で消す）、途中で止まっても次の回で続きから書ける。
    name はまとまりの名前の先頭（時刻など。並べたときに古い順になるように）。取り分けたものが無ければ None。
    """
    async with r.pipeline(transaction=False) as pipe:
        for key in keys:
            pipe.exists(key)
        flags = await pipe.execute()
    existing = [key for key, flag in zip(keys, flags) if flag]
    batch = f"{name}-{uuid.uuid4().hex[:12]}"
    async with r.pipeline(transaction=True) as pipe:
        for key in existing:
            pipe.rename(key, f"{key}#{batch}")
            pipe.expire(f"{key}#{batch}", BATCH_TTL_SECONDS)
        if existing:
            pipe.sadd(f"{pending_key}:{batch}", *existing)
            pipe.expire(f"{pending_key}:{batch}", BATCH_TTL_SECONDS)
            pipe.sadd(pending_key, batch)
        if also_srem:
            pipe.srem(*also_srem)
        # EXISTS の後に期限切れで消えたキーの RENAME は失敗するが、ほかはそのまま進める
        await pipe.execute(raise_on_error=False)
    return batch if existing else None


async def pending_batches(r: Any, pending_key: str) -> list[str]:
    """まだ DB に書き終えていないまとまり（古い順）。"""
    return sorted(_text(x) for x in await r.smembers(pending_key))


async def read_batch(r: Any, pending_key: str, batch: str) -> dict[str, dict]:
    """取り分けたまとまりの中身（元のキー → ハッシュの中身）。"""
    keys = sorted(_text(x) for x in await r.smembers(f"{pending_key}:{batch}"))
    if not keys:
        return {}
    async with r.pipeline(transaction=False) as pipe:
        for key in keys:
            pipe.hgetall(f"{key}#{batch}")
        values = await pipe.execute()
    return dict(zip(keys, values))


async def finish_batch(r: Any, pending_key: str, batch: str, keys: Iterable[str]) -> None:
    """DB に書き終えたまとまりを Redis から消す。"""
    async with r.pipeline(transaction=True) as pipe:
        pipe.delete(*[f"{key}#{batch}" for key in keys], f"{pending_key}:{batch}")
        pipe.srem(pending_key, batch)
        await pipe.execute()


async def mark_batch(db: asyncpg.Connection, batch: str, kind: str) -> bool:
    """DB のトランザクションの中で、書き込みの前に呼ぶ。初めてのまとまりなら True（書いてよい）、もう書いたものなら False。
    書き込みと同じトランザクションで記録するので、書き込みが取り消されれば記録も取り消される。"""
    return await db.fetchval(
        "INSERT INTO stats_batches (batch, kind) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING true",
        batch, kind,
    ) is not None


async def rollup(db: asyncpg.Connection, *, now: datetime.datetime | None = None) -> dict[str, int]:
    """終わった時間のカウンターを Redis から取り分けて DB に書く（worker の stats_rollup から1時間ごとに）。"""
    r = get_redis()
    if r is None:
        raise RuntimeError("Redis が使えないため統計の移し替えができません")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    # この worker 自身がためている分も先に送っておく
    await flush()
    for label in sorted(_text(x) for x in await r.smembers(HOURS_KEY)):
        try:
            hour = hour_from_label(label)
        except ValueError:
            await r.srem(HOURS_KEY, label)
            continue
        if hour + datetime.timedelta(hours=1, seconds=ROLLUP_GRACE_SECONDS) > now:
            continue  # まだ終わっていない（各プロセスの最後の送信を待つ）
        await claim_batch(
            r, [COUNTER_KEY.format(label), GAUGE_KEY.format(label)],
            pending_key=ROLLUP_PENDING_KEY, name=label, also_srem=(HOURS_KEY, label),
        )

    moved_hours = 0
    moved_rows = 0
    skipped = 0
    # 前の回に途中で止まった分も含めて、古い時間から書く（ゲージの日ごとの値は後に書いた時間のものが残る）
    for batch in await pending_batches(r, ROLLUP_PENDING_KEY):
        data = await read_batch(r, ROLLUP_PENDING_KEY, batch)
        counters: dict[tuple[str, str], float] = {}
        gauges: dict[tuple[str, str], float] = {}
        hour: datetime.datetime | None = None
        for key, raw in data.items():
            try:
                hour = hour_from_label(key.rsplit(":", 1)[1])
            except (IndexError, ValueError):
                continue
            if key.startswith("stats:c:"):
                counters = _decode(raw)
            else:
                gauges = _decode(raw)
        if hour is not None and (counters or gauges):
            async with db.transaction():
                if await mark_batch(db, batch, "rollup"):
                    await write_hour(db, hour, counters, gauges)
                    moved_hours += 1
                    moved_rows += len(counters) + len(gauges)
                else:
                    skipped += 1  # 前の回に書き終えてから止まった分。Redis から消すだけ
        await finish_batch(r, ROLLUP_PENDING_KEY, batch, data.keys())

    deleted = await db.execute(
        f"DELETE FROM stats_hourly WHERE hour < now() - interval '{HOURLY_RETENTION_DAYS} days'"
    )
    await db.execute(
        f"DELETE FROM stats_batches WHERE processed_at < now() - interval '{BATCHES_RETENTION_DAYS} days'"
    )
    try:
        deleted_rows = int(deleted.split()[-1])
    except (ValueError, IndexError):
        deleted_rows = 0
    return {"hours": moved_hours, "rows": moved_rows, "skipped": skipped, "deleted_hourly": deleted_rows}


def _reset_for_tests() -> None:
    global _counters, _gauges, _seen_per_hour
    _counters, _gauges, _seen_per_hour = {}, {}, {}


# ---------- よく使う数え方 ----------
LATENCY_BUCKETS_MS = (50, 100, 250, 500, 1000, 2500, 5000)


def latency_bucket(seconds: float) -> str:
    """応答時間の幅（ミリ秒の上端。最後は inf）。"""
    ms = seconds * 1000
    for edge in LATENCY_BUCKETS_MS:
        if ms <= edge:
            return str(edge)
    return "inf"


def _endpoint_kind(endpoint: str) -> str:
    path = (endpoint or "").split("?", 1)[0].strip("/")
    if not path:
        return NONE
    if path.endswith("/battlelog"):
        return "battlelog"
    head = path.split("/", 1)[0]
    head = "".join(ch for ch in head if ch.isalnum() or ch in "_-")[:30]
    return head or NONE


def record_api_call(provider: str, endpoint: str, status: int | None, seconds: float, *, failure: str | None = None) -> None:
    """外部 API の呼び出しを数える（D5）。status は HTTP ステータス、通信エラー・タイムアウトは failure に 'timeout'・'error'。"""
    try:
        if failure:
            result = failure
        elif status is None:
            result = "error"
        elif 200 <= status < 300:
            result = "ok"
        elif status in (403, 404, 429, 503):
            result = str(status)
        else:
            result = "4xx" if status < 500 else "5xx"
        kind = _endpoint_kind(endpoint)
        incr_raw("api.call", f"endpoint={kind};provider={provider};result={result}")
        incr_raw("api.latency", f"bucket={latency_bucket(seconds)};provider={provider}")
    except Exception:
        pass


def record_currency(direction: str, reason: str, *, tokens: int = 0, tickets: int = 0, elixirs: int = 0) -> None:
    """トークン・チケット・エリクサーの増減を台帳に数える（E1）。direction は 'in'（増えた）か 'out'（減った）。"""
    for name, amount in (("token", tokens), ("ticket", tickets), ("elixir", elixirs)):
        if amount:
            incr(f"{name}.{direction}", amount, reason=reason)
