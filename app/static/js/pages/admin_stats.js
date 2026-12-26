// 管理者向けの統計データ（templates/admin/stats.html・css/pages/admin_stats.css。docs/plans/admin_stats_plan_2026-12-06.md 14章）。
// 数字は /admin/api/stats/catalog（定義の一覧）・series（時系列）・annotations（注釈）から読む。
// タブごとのカードは TAB_CARDS に並べる。定義の一覧にあってここに無い指標（hidden を除く）は、タブの最後に汎用のカードで出す。
(function () {
    'use strict';
    const root = document.getElementById('adminStats');
    if (!root) return;

    const API = { catalog: root.dataset.catalog, series: root.dataset.series, notes: root.dataset.annotations, noteSave: root.dataset.annotationSave, noteDelete: root.dataset.annotationDelete };
    const PREF_KEY = 'bi_admin_stats_prefs';
    const FIRST_DAY = '2025-05-23';  // 旧統計データの最初の日（最も古い記録）
    const DAY_MS = 86400000;
    const MAX_BATCH_METRICS = 12;
    const MAX_CONCURRENT_REQUESTS = 4;
    const CHART_FONT = "-apple-system, BlinkMacSystemFont, 'Hiragino Kaku Gothic ProN', 'Segoe UI', 'Yu Gothic UI', 'Meiryo', Roboto, 'Noto Sans JP', sans-serif";
    const PALETTE = ['#356ae6', '#f26b1d', '#10a36e', '#f2a900', '#e5468c', '#7a4dea', '#e23a3a', '#14b0d6', '#7cb518', '#b44fd8', '#c77a2f', '#2bc4a0'];
    const OTHER_COLOR = '#b4b4b4';
    const IN_COLOR = '#16a34a', OUT_COLOR = '#e5383b';
    const KINDS = {
        release: ['リリース', '#356ae6'], campaign: ['企画', '#f2a900'], tournament: ['大会', '#10a36e'], outage: ['障害', '#e23a3a'],
        game_update: ['ブロスタ', '#7a4dea'], notice: ['お知らせ', '#14b0d6'], config: ['設定', '#a1714f'], deploy: ['デプロイ', '#8f8f8f'], other: ['その他', '#b44fd8'],
    };
    const KIND_NAMES = { game_update: 'ブロスタアップデート', outage: '障害', config: '設定変更', notice: 'お知らせ・告知', campaign: '企画', tournament: '大会', release: 'リリース', deploy: 'デプロイ', other: 'その他' };
    const RANGES = [[7, '7日'], [30, '30日'], [90, '90日'], [365, '1年'], ['all', '全期間']];
    const HOURLY_MAX_RANGE = 7;

    // ---------- タブごとのカード ----------
    const TILES = [
        { metric: 'users.dau' }, { metric: 'users.new' }, { metric: 'req.count', where: 'bot:0', label: 'リクエスト（ボットを除く）' },
        { metric: 'board.posts' }, { metric: 'board.messages' }, { metric: 'image.jobs' }, { metric: 'campaign.minigame_plays' },
        { metric: 'token.in' }, { metric: 'token.out' }, { metric: 'calc.latency', where: 'q:p95', label: '応答時間（p95）' },
        { metric: 'calc.error_rate' }, { metric: 'users.total' },
    ];
    const MOVER_METRICS = ['users.new', 'board.posts', 'board.messages', 'board.chatters', 'board.posters', 'image.jobs', 'image.users',
        'campaign.minigame_plays', 'moderation.reports', 'feedback.new', 'board.reactions', 'board.votes', 'tournament.entries', 'purchase.events',
        'users.dau', 'req.count', 'token.in', 'token.out', 'battles.saved', 'player_update.new_battles'];
    const L = (metric, o) => ({ type: 'line', metric, ...o });
    const MULTI = (key, title, unit, metrics, o) => ({ type: 'multi', key, title, unit, metrics, ...o });
    const BY_SERVER = { by: ['server'], initialBy: 'server', fixedBy: true };
    const logBy = ['route', 'platform', 'lang', 'auth', 'bot'];
    const LOG_CARDS = {
        access: [
            L('log.requests', { by: logBy, span: 2 }),
            L('log.pageviews', { by: logBy, span: 2 }),
            L('log.referrer', { by: ['origin'], initialBy: 'origin' }),
            L('log.players_viewed'),
        ],
        system: [
            L('log.response_time', { by: ['server'], span: 2 }),
            L('log.errors', { by: ['status', 'route'] }),
            L('log.error_rate', { by: ['route'] }),
            L('log.route_time', { by: ['route'], initialBy: 'route', fixedBy: true, span: 2 }),
        ],
    };
    const english = document.documentElement.lang === 'en';
    const logTitles = {
        'log.requests': 'Requests', 'log.pageviews': 'Page views', 'log.referrer': 'Referrers',
        'log.players_viewed': 'Unique player tags viewed per day', 'log.response_time': 'Response time',
        'log.errors': 'HTTP errors', 'log.error_rate': 'HTTP error rate', 'log.route_time': 'Response time by page',
    };
    const logHelp = {
        'log.requests': 'Requests to Japanese and English routes, including bots. Earlier logs lack login or platform data. Short user agents can prevent bot classification.',
        'log.pageviews': 'Successful GET requests to known pages, including bots. Excludes API calls and fragments.',
        'log.referrer': 'Referrers for page views since July 11, 2025. A missing referrer does not necessarily mean direct traffic.',
        'log.players_viewed': 'Distinct player tags on profile, battle and stats pages since July 11, 2025. Weekly and monthly points show daily averages.',
        'log.response_time': 'Percentiles estimated from response time buckets. Server breakdown defaults to p95.',
        'log.errors': 'HTTP 4xx and 5xx responses.',
        'log.error_rate': 'Percentage of recorded responses with a 4xx or 5xx status.',
        'log.route_time': 'Estimated p95 response time by page.',
    };
    const logDims = { route: 'Page', platform: 'Platform', lang: 'Language', auth: 'Login', bot: 'Bot', origin: 'Referrer', server: 'Server', status: 'Status' };
    function logLabel(s, by) {
        if (!english || !inLogs()) return s.label;
        if (by === 'bot') return ({0: 'Not flagged', 1: 'Bot', unknown: 'Undetermined'})[s.key] || s.label;
        return ({total: 'Total', unobserved: 'Not recorded', unknown: 'Unknown', '(unknown)': 'Unknown page', '(other)': 'Other',
            none: 'No referrer', internal: 'Internal', invalid: 'Invalid', other: 'Other sites', in: 'Signed in', out: 'Signed out',
            app: 'App', ja: 'Japanese', en: 'English', parent: 'Parent', child: 'Child', p50: 'Median', p95: 'p95'})[s.key] || s.label;
    }
    const sourcePanel = root.querySelector('.as-source');
    const logEnd = root.querySelector('[data-ctl="log-end"]');
    let useLogs = false;
    const hasLogs = () => sourcePanel && CAT?.logRange && LOG_CARDS[S.tab]?.some(c => metricOf(c.metric));
    const inLogs = () => useLogs && hasLogs();

    const TAB_CARDS = {
        overview: [{ type: 'tiles', span: 2 }, { type: 'movers' }, { type: 'notes' }],
        users: [
            L('users.dau', { by: ['platform', 'lang'], span: 2 }),
            MULTI('dau_wau_mau', 'DAU・WAU・MAU', '人', [{ metric: 'users.dau' }, { metric: 'users.wau' }, { metric: 'users.mau' }]),
            L('calc.dau_mau'),
            L('users.new', { by: ['lang'] }),
            L('users.total', { by: ['lang'] }),
            MULTI('active', '過去30日間のアクティブユーザー', '人', [{ metric: 'users.active30' }, { metric: 'users.active30_delete_ads', label: 'うち広告削除' }]),
            L('user.register', { by: ['platform', 'lang'] }),
            L('user.login', { by: ['platform', 'lang'] }),
            L('users.pv_total'),
            { type: 'dist', metric: 'users.bookmarks' }, { type: 'dist', metric: 'users.history' },
            { type: 'dist', metric: 'users.bookmark_limit' }, { type: 'dist', metric: 'users.history_limit' },
            { type: 'dist', metric: 'users.sub_accounts' }, { type: 'dist', metric: 'users.club_bookmarks' },
            MULTI('limits', '上限到達ユーザー', '人', [{ metric: 'users.bookmarks_at_limit' }, { metric: 'users.history_at_limit' }]),
            { type: 'dist', metric: 'users.tutorial_done', sort: 'value' },
            { type: 'dist', metric: 'users.setting_on', sort: 'value', span: 2 },
            L('push.devices', { by: ['platform'] }), L('push.users', { by: ['platform'] }),
        ],
        access: [
            L('req.count', { by: ['platform', 'auth', 'bot', 'lang'], span: 2 }),
            L('req.count', { key: 'access:routes', title: 'リクエスト上位ページ（ボットを除く）', where: 'bot:0', by: ['route'], initialBy: 'route', fixedBy: true, top: 10, span: 2 }),
            L('req.country', { where: 'bot:0', title: '国・地域（ボットを除く）', by: ['country'], initialBy: 'country', top: 8 }),
            L('req.app_version', { by: ['version', 'platform'], initialBy: 'version', top: 8 }),
            L('search.count', { by: ['result', 'kind', 'opt'], initialBy: 'result' }),
        ],
        features: [
            L('image.jobs', { by: ['type', 'platform', 'ticket', 'status', 'lang'], span: 2 }),
            L('image.users'),
            MULTI('image_times', '画像生成の待ち時間・処理時間', '秒', [
                { metric: 'image.wait_seconds', where: 'q:p50', label: '待ち（中央値）' }, { metric: 'image.wait_seconds', where: 'q:p95', label: '待ち（p95）' },
                { metric: 'image.process_seconds', where: 'q:p50', label: '処理（中央値）' }, { metric: 'image.process_seconds', where: 'q:p95', label: '処理（p95）' }]),
            L('feature.auto_track', { by: ['pay', 'state'], initialBy: 'pay' }),
            L('feature.auto_track_days', { by: ['pay', 'state'] }),
            L('feature.retention', { by: ['pay'] }),
            L('feature.retention_months', { by: ['pay'] }),
            L('reward.claim', { by: ['key'], initialBy: 'key', top: 10, span: 2 }),
            L('mission.users'),
            MULTI('missions', 'デイリーミッション（日替わり）', '件', [{ metric: 'mission.assigned', label: '割り当て' }, { metric: 'mission.done', label: '達成' }, { metric: 'mission.claimed', label: '受け取り' }]),
            L('calc.mission_done_rate', { by: ['slot', 'mission'], initialBy: 'slot', top: 12 }),
            L('mission.done', { by: ['mission', 'slot'], initialBy: 'mission', top: 12, span: 2 }),
            L('streak.users', { by: ['days'], initialBy: 'days', fixedBy: true }),
            L('streak.milestone', { by: ['days'] }), L('streak.restore', { by: ['missed'] }),
            L('push.send', { by: ['kind', 'result', 'platform'], initialBy: 'result' }),
            MULTI('announcement_push', 'お知らせプッシュ配信数', '通', [{ metric: 'push.announcement_sent', label: '送信' }, { metric: 'push.announcement_failed', label: '失敗' }, { metric: 'push.announcement_gone', label: '無効端末' }]),
            L('media.uploads', { by: ['kind'] }),
            L('account.player_events', { by: ['action'], initialBy: 'action' }),
        ],
        board: [
            L('board.posts', { by: ['type', 'deleted'], span: 2 }),
            L('board.posters', { by: ['auth'] }),
            L('calc.reply_rate', { by: ['type'], initialBy: 'type', top: 12, only: ['general', 'team', 'friend', 'club'] }),
            L('board.first_reply_minutes', { where: 'q:p50', by: ['type'], initialBy: 'type', fixedBy: true, top: 12, only: ['general', 'team', 'friend', 'club'] }),
            L('board.messages', { by: ['thread', 'kind'] }),
            L('board.chatters'),
            MULTI('reactions', 'リアクション・いいね・リポスト', '件', [{ metric: 'board.reactions' }, { metric: 'board.votes' }, { metric: 'board.reposts' }]),
            MULTI('gifts', 'トークンギフト', '', [{ metric: 'board.gifts', label: '回数' }, { metric: 'board.gift_givers', label: '送付ユーザー' }]),
            L('moderation.reports', { by: ['category', 'target'] }),
            MULTI('moderation', 'ブロック・ペナルティ', '件', [{ metric: 'moderation.blocks' }, { metric: 'moderation.penalties' }]),
            L('feedback.new', { by: ['type', 'platform'] }),
            MULTI('board_totals', '投稿・メッセージ累計', '件', [{ metric: 'board.posts_total' }, { metric: 'board.messages_total' }]),
        ],
        campaigns: [
            L('campaign.minigame_plays', { by: ['method'] }),
            L('minigame.play', { by: ['via', 'method'], initialBy: 'via' }),
            MULTI('minigame_people', 'ミニゲームプレイユーザー・ボーナス', '', [{ metric: 'campaign.minigame_players' }, { metric: 'campaign.minigame_bonus' }]),
            MULTI('giveaway', '事前応募型の応募', '', [{ metric: 'campaign.giveaway_entries', label: '口数' }, { metric: 'campaign.giveaway_entrants', label: '応募ユーザー' }]),
            L('campaign.reward_link_claims', { by: ['source'] }),
            MULTI('tournaments', '大会の作成・公開・終了・中止', '件', [{ metric: 'tournament.created', label: '作成' }, { metric: 'tournament.published', label: '公開' }, { metric: 'tournament.finished', label: '終了' }, { metric: 'tournament.cancelled', label: '中止' }], { span: 2 }),
            MULTI('tournament_entries', '大会エントリー・チェックイン', '件', [{ metric: 'tournament.entries' }, { metric: 'tournament.checkins' }]),
        ],
        economy: [
            { type: 'pair', key: 'tokens', title: 'トークン発行・消費', in: 'token.in', out: 'token.out', unit: 'トークン', span: 2 },
            L('token.in', { by: ['reason'], initialBy: 'reason', top: 10 }),
            L('token.out', { by: ['reason'], initialBy: 'reason', top: 10 }),
            { type: 'pair', key: 'tickets', title: 'チケット発行・消費', in: 'ticket.in', out: 'ticket.out', unit: '枚' },
            { type: 'pair', key: 'elixirs', title: 'エリクサー発行・消費', in: 'elixir.in', out: 'elixir.out', unit: 'エリクサー' },
            L('economy.balance', { key: 'economy:token_balance', title: 'トークン残高合計', where: 'currency:token' }),
            L('economy.holders', { by: ['currency'], initialBy: 'currency', fixedBy: true }),
            MULTI('token_percentiles', 'トークン残高（過去30日間のアクティブユーザー）', 'トークン', [{ metric: 'economy.balance_p50', where: 'currency:token', label: '中央値' }, { metric: 'economy.balance_p90', where: 'currency:token', label: '90パーセンタイル' }]),
            L('economy.at_limit', { where: 'currency:token', title: 'トークン上限到達ユーザー' }),
            L('economy.balance', { key: 'economy:other_balance', title: 'チケット・エリクサー残高合計', by: ['currency'], initialBy: 'currency', fixedBy: true, only: ['ticket', 'elixir'] }),
            L('tournament.tokens', { by: ['kind'], initialBy: 'kind' }),
            L('board.gift_tokens'), L('board.gift_fees'), L('board.repost_tokens'),
            MULTI('campaign_tokens', '企画関連トークン', 'トークン', [{ metric: 'campaign.minigame_tokens', label: 'ミニゲーム消費' }, { metric: 'campaign.giveaway_tokens', label: '事前応募型消費' }, { metric: 'campaign.minigame_bonus_tokens', label: 'ミニゲームボーナス' }]),
            L('campaign.minigame_tickets'),
        ],
        revenue: [
            L('purchase.events', { by: ['product', 'type'], initialBy: 'product', span: 2 }),
            L('purchase.users'),
            L('users.delete_ads'),
            L('calc.active_delete_ads'),
            L('users.active30_delete_ads'),
        ],
        collection: [
            L('player_update.n', { by: ['group'], initialBy: 'group', span: 2 }),
            L('player_update.new_battles', { by: ['group'], initialBy: 'group' }),
            MULTI('found', '新規バトルの検出状況', '人', [{ metric: 'player_update.new_none' }, { metric: 'player_update.new_some' }, { metric: 'player_update.new_all' }]),
            MULTI('stages', 'プレイヤーアップデートの段階', '人', [{ metric: 'player_update.stage1' }, { metric: 'player_update.stage2' }, { metric: 'player_update.stage3' }]),
            L('player_update.due'), L('player_update.errors', { by: ['group'] }),
            L('battles.saved', { by: ['type', 'mode'], initialBy: 'type', span: 2 }),
            L('api.call', { by: ['provider', 'result', 'endpoint'], initialBy: 'provider' }),
            L('calc.api_latency', { by: ['provider'] }),
            L('player.discovered', { by: ['source'] }),
            MULTI('players', 'プレイヤー数', '人', [{ metric: 'players.total' }, { metric: 'players.viewed' }, { metric: 'players.auto_acquire' }]),
            MULTI('players_other', '無効・非アクティブプレイヤー', '人', [{ metric: 'players.invalid' }, { metric: 'players.inactive' }]),
            MULTI('rows', 'ログ・バトル数', '件', [{ metric: 'player_logs.total' }, { metric: 'battles.total_estimate' }]),
            L('clubs.total'),
        ],
        system: [
            L('calc.latency', { by: ['server'], span: 2 }),
            L('calc.error_rate'),
            L('req.error', { by: ['status', 'route'], initialBy: 'status' }),
            L('req.blocked', { by: ['reason', 'bot'], initialBy: 'reason' }),
            L('calc.route_latency', { by: ['route'], initialBy: 'route', fixedBy: true, top: 10, span: 2 }),
            L('host.load5', BY_SERVER), L('host.mem_available_bytes', BY_SERVER), L('host.swap_free_bytes', BY_SERVER), L('host.disk_used_bytes', BY_SERVER),
            L('db.size_bytes'), L('db.connections_by_state', { by: ['state'], initialBy: 'state' }),
            MULTI('db_xact', 'DBコミット・ロールバック（日次差分）', '回', [{ metric: 'db.xact_commit_total' }, { metric: 'db.xact_rollback_total' }]),
            L('db.temp_bytes_total'),
            MULTI('redis_memory', 'Redisメモリ', 'バイト', [{ metric: 'redis.used_memory' }, { metric: 'redis.used_memory_rss' }]),
            L('redis.keys'),
            MULTI('redis_hits', 'Redisヒット・ミス（日次差分）', '回', [{ metric: 'redis.keyspace_hits_total' }, { metric: 'redis.keyspace_misses_total' }]),
            L('worker.runs', { by: ['status', 'task'], initialBy: 'status' }),
            L('worker.seconds', { by: ['task'], initialBy: 'task', top: 10, span: 2 }),
            { type: 'dist', metric: 'db.table_bytes', sort: 'value', span: 2 },
        ],
    };

    // ---------- 状態 ----------
    const readJson = (k, d) => { try { const v = JSON.parse(localStorage.getItem(k) || 'null'); return v == null ? d : v; } catch (e) { return d; } };
    const writeJson = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* 保存不可でも続行 */ } };
    const S = Object.assign({ tab: 'overview', range: 30, grain: 'auto', compare: false, by: {}, kinds: { deploy: false } }, readJson(PREF_KEY, {}));
    const save = () => writeJson(PREF_KEY, S);
    let CAT = null;
    let charts = [];
    let renderSeq = 0;
    const seriesCache = new Map();

    // ---------- 日付・数 ----------
    const jstToday = () => new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
    const addDays = (ymd, n) => new Date(Date.parse(ymd + 'T00:00:00Z') + n * DAY_MS).toISOString().slice(0, 10);
    const daysBetween = (a, b) => Math.round((Date.parse(b + 'T00:00:00Z') - Date.parse(a + 'T00:00:00Z')) / DAY_MS);
    const hourlyAllowed = () => !inLogs() && S.range !== 'all' && S.range <= HOURLY_MAX_RANGE;
    function grainOptions() {
        if (english && inLogs()) return [['auto', 'Auto'], ['day', 'Day'], ['week', 'Week'], ['month', 'Month']];
        const opts = [['auto', '自動'], ['day', '日'], ['week', '週'], ['month', '月']];
        if (hourlyAllowed()) opts.splice(1, 0, ['hour', '時']);
        return opts;
    }
    function period() {
        // 概要タブは常に昨日までの日次集計、それ以外は1時間ごと選択時のみ今日まで
        const hourly = S.tab !== 'overview' && S.grain === 'hour' && hourlyAllowed();
        const to = inLogs() ? (S.range === 'all' ? CAT.logRange.to : logEnd.value) : hourly ? jstToday() : addDays(jstToday(), -1);
        const first = inLogs() ? CAT.logRange.from : FIRST_DAY;
        const candidate = S.range === 'all' ? first : addDays(to, -(S.range - 1));
        const from = inLogs() && candidate < first ? first : candidate;
        const grain = S.tab === 'overview' ? 'day' : hourly ? 'hour' : S.grain !== 'auto' && S.grain !== 'hour' ? S.grain : (S.range === 'all' ? 'month' : S.range >= 365 ? 'week' : 'day');
        return { from, to, grain, days: daysBetween(from, to) + 1 };
    }
    function grainFor(m, P) {
        if (P.grain === 'hour' && !(m && m.hourly)) return { grain: 'day', from: addDays(P.from, -1), to: addDays(P.to, -1), fallback: true };
        return { grain: P.grain, from: P.from, to: P.to, fallback: false };
    }
    const lastFullDay = (P) => (P.grain === 'hour' ? addDays(P.to, -1) : P.to);
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const nf = (n, d) => (n == null || isNaN(n) ? '—' : Number(n).toLocaleString('ja-JP', { maximumFractionDigits: d == null ? 0 : d, minimumFractionDigits: 0 }));
    function fmt(v, unit, compact) {
        if (v == null || isNaN(v)) return '—';
        if (inLogs() && unit === '件') return nf(v, 1) + (english ? '' : '件');
        if (english && inLogs()) {
            if (unit === 'ミリ秒') return nf(v, 1) + ' ms';
            if (unit === '回') return nf(v, v % 1 ? 1 : 0);
        }
        if (unit === '%') return nf(v, 1) + '%';
        if (unit === 'バイト') {
            const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; let x = v;
            while (Math.abs(x) >= 1024 && i < u.length - 1) { x /= 1024; i++; }
            return nf(x, x < 10 ? 2 : 1) + u[i];
        }
        if (unit === '秒' || unit === '分' || unit === 'ミリ秒') return nf(v, Math.abs(v) < 10 ? 2 : Math.abs(v) < 100 ? 1 : 0) + unit;
        if (compact && Math.abs(v) >= 10000) return nf(v / 10000, Math.abs(v) >= 1000000 ? 0 : 1) + '万' + (unit || '');
        return nf(v, Math.abs(v) < 10 && v % 1 ? 2 : 0) + (unit || '');
    }
    function axisLabel(p, grain) {
        if (grain === 'hour') return `${Number(p.slice(8, 10))}日${Number(p.slice(11, 13))}時`;
        if (grain === 'month') return `${p.slice(0, 4)}/${Number(p.slice(5, 7))}`;
        return `${Number(p.slice(5, 7))}/${Number(p.slice(8, 10))}`;
    }
    const grainWord = { hour: '1時間ごと', day: '日ごと', week: '週ごと', month: '月ごと' };
    const metricOf = (key) => (CAT && CAT.metrics[key]) || null;

    // ---------- 読み込み（バッチ統合＋同時接続制限） ----------
    let activeRequests = 0;
    const reqQueue = [];
    function runLimited(fn) {
        return new Promise((resolve, reject) => {
            const run = () => {
                activeRequests++;
                Promise.resolve().then(fn).then(resolve, reject).finally(() => {
                    activeRequests--;
                    if (reqQueue.length) reqQueue.shift()();
                });
            };
            if (activeRequests < MAX_CONCURRENT_REQUESTS) run();
            else reqQueue.push(run);
        });
    }
    async function getJson(url, opts) {
        const res = await fetch(url, Object.assign({ headers: { Accept: 'application/json' }, credentials: 'same-origin' }, opts || {}));
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.success === false) throw new Error(data.message || `読み込みに失敗しました（${res.status}）`);
        return data;
    }

    const pendingBatches = new Map();
    let batchScheduled = false;
    function seriesCacheKey(q) {
        return JSON.stringify([q.metric, q.from, q.to, q.grain || 'day', q.by || '', q.where || '', q.top || '']);
    }
    function requestChunk(group, chunk) {
        const params = new URLSearchParams({
            metric: chunk.map((x) => x.metric).join(','),
            from: group.from, to: group.to, grain: group.grain,
        });
        if (group.by) params.set('by', group.by);
        if (group.where) params.set('where', group.where);
        if (group.top) params.set('top', group.top);
        const url = `${API.series}?${params}`;
        runLimited(() => getJson(url)).then((data) => {
            const byMetric = new Map((data.results || []).map((r) => [r.metric, r]));
            chunk.forEach((item) => {
                const r = byMetric.get(item.metric);
                if (r) item.resolve(r);
                else {
                    seriesCache.delete(item.cacheKey);
                    item.reject(new Error(`指標が見つかりません: ${item.metric}`));
                }
            });
        }).catch((err) => {
            // まとめた中の1つが失敗しても、ほかのカードを巻き込まないよう1つずつ読み直す
            if (chunk.length > 1) { chunk.forEach((item) => requestChunk(group, [item])); return; }
            chunk.forEach((item) => {
                seriesCache.delete(item.cacheKey);
                item.reject(err);
            });
        });
    }
    function flushBatches() {
        batchScheduled = false;
        const groups = Array.from(pendingBatches.values());
        pendingBatches.clear();
        for (const group of groups) {
            for (let i = 0; i < group.items.length; i += MAX_BATCH_METRICS) {
                requestChunk(group, group.items.slice(i, i + MAX_BATCH_METRICS));
            }
        }
    }
    function fetchSeries(q) {
        const key = seriesCacheKey(q);
        if (seriesCache.has(key)) return seriesCache.get(key);
        const groupKey = JSON.stringify([q.from, q.to, q.grain || 'day', q.by || '', q.where || '', q.top || '']);
        const promise = new Promise((resolve, reject) => {
            if (!pendingBatches.has(groupKey)) {
                pendingBatches.set(groupKey, { from: q.from, to: q.to, grain: q.grain || 'day', by: q.by || '', where: q.where || '', top: q.top || '', items: [] });
            }
            pendingBatches.get(groupKey).items.push({ metric: q.metric, cacheKey: key, resolve, reject });
            if (!batchScheduled) {
                batchScheduled = true;
                queueMicrotask(flushBatches);
            }
        });
        seriesCache.set(key, promise);
        return promise;
    }

    let notesCache = null;
    function fetchNotes(from, to) {
        const key = `${from}|${to}`;
        if (!notesCache || notesCache.key !== key) {
            notesCache = { key, p: runLimited(() => getJson(`${API.notes}?from=${from}&to=${to}`)).then((d) => d.annotations).catch((e) => { notesCache = null; throw e; }) };
        }
        return notesCache.p;
    }
    const visibleNotes = (notes) => notes.filter((n) => S.kinds[n.kind] !== false);

    // ---------- 吹き出し（ページに1つ） ----------
    // 中身は固定なので、マウスには追従させず、対象の要素の上（入らなければ下）に固定して出す。タッチでは「?」を押すと開閉する
    let tipEl = null, tipFor = null, lastPointer = 'mouse';
    const TIP_KEY = /^(記録開始|注意|単位|前期間): ?(.*)$/;
    function fillTip(text) {
        tipEl.replaceChildren();
        text.split('\n').forEach((line, i) => {
            const row = document.createElement('span');
            row.className = 'as-tip__line';
            const m = line.match(TIP_KEY);
            if (m) {
                const k = document.createElement('span');
                k.className = 'as-tip__k';
                k.textContent = m[1];
                row.append(k, m[2]);
            } else {
                row.textContent = line;
                if (i === 0 && /^[-+]?[\d,.]+\D{0,6}$/.test(line)) row.classList.add('as-tip__line--main');
            }
            tipEl.appendChild(row);
        });
    }
    function showTip(target) {
        if (!tipEl) { tipEl = document.createElement('div'); tipEl.className = 'as-tip'; tipEl.setAttribute('role', 'tooltip'); document.body.appendChild(tipEl); }
        if (tipFor === target && tipEl.classList.contains('is-on')) return;
        tipFor = target;
        fillTip(target.dataset.tip || '');
        tipEl.classList.remove('is-on', 'is-below');
        const r = target.getBoundingClientRect();
        const vw = document.documentElement.clientWidth;
        const w = tipEl.offsetWidth, h = tipEl.offsetHeight;
        const cx = r.left + r.width / 2;
        const left = Math.max(8, Math.min(cx - w / 2, vw - w - 8));
        const below = r.top - h - 10 < 60;  // 上のナビゲーションに重なるときは下に出す
        tipEl.classList.toggle('is-below', below);
        tipEl.style.left = left + 'px';
        tipEl.style.top = (below ? r.bottom + 10 : r.top - h - 10) + 'px';
        tipEl.style.setProperty('--ax', Math.max(14, Math.min(cx - left, w - 14)) + 'px');
        void tipEl.offsetWidth;  // 出る向きを決めてから表示の動きを始める
        tipEl.classList.add('is-on');
    }
    const hideTip = () => { tipFor = null; if (tipEl) tipEl.classList.remove('is-on'); };
    const tipTarget = (el) => (el && el.closest ? el.closest('.as [data-tip]') : null);
    document.addEventListener('pointerdown', (e) => { lastPointer = e.pointerType || 'mouse'; }, { capture: true, passive: true });
    document.addEventListener('pointerover', (e) => {
        if (e.pointerType === 'touch') return;
        const t = tipTarget(e.target);
        if (t) showTip(t);
    });
    document.addEventListener('pointerout', (e) => {
        if (e.pointerType === 'touch' || !tipFor) return;
        if (tipTarget(e.target) === tipFor && !tipFor.contains(e.relatedTarget)) hideTip();
    });
    document.addEventListener('click', (e) => {
        if (lastPointer !== 'touch') return;
        const t = tipTarget(e.target);
        if (t && t.classList.contains('as-help')) { if (tipFor === t) hideTip(); else showTip(t); } else hideTip();
    });
    document.addEventListener('focusin', (e) => { const t = tipTarget(e.target); if (t && t.matches(':focus-visible')) showTip(t); });
    document.addEventListener('focusout', (e) => { if (tipTarget(e.target) === tipFor) hideTip(); });
    window.addEventListener('scroll', hideTip, { passive: true });
    window.addEventListener('resize', hideTip, { passive: true });

    // ---------- グラフ共通部品 ----------
    function theme() {
        const cs = getComputedStyle(root);
        const v = (n) => cs.getPropertyValue(n).trim();
        return {
            card: v('--as-card') || '#fff',
            mut: v('--as-mut') || '#666',
            legend: v('--as-legend') || '#555',
            grid: v('--color-eee') || '#eee',
            band: v('--as-band') || 'rgba(0,0,0,.05)',
            accent: v('--as-accent') || '#356ae6',
        };
    }
    // 期間中の一部だけ推計の場合は、長期間のグラフでも該当する点を残す。
    function estimateStyle(points) {
        const estimated = points.map((p) => p[2] === 'estimate');
        if (!estimated.some(Boolean)) return {};
        if (!points.some((p) => p[1] != null && p[2] !== 'estimate')) return { estimated };
        return {
            estimated,
            pointStyle: estimated.map((flag) => flag ? 'rectRot' : 'circle'),
            pointRadius: estimated.map((flag) => flag ? 4 : (points.length <= 31 ? 2 : 0)),
        };
    }
    const sourceWords = document.documentElement.lang === 'en'
        ? { log: 'From logs', mixed: 'Mixed sources', estimate: 'Estimate', partial: 'Partial data' }
        : { log: 'ログ復元', mixed: '集計元が混在', estimate: '推計', partial: '部分記録' };
    function sourceSuffix(source, partial) {
        const words = [sourceWords[source], partial && sourceWords.partial].filter(Boolean);
        return words.length ? `（${words.join('・')}）` : '';
    }
    function pointNotes(series) {
        const partial = new Set(series?.partial);
        return (series?.points || []).map(([day, , source]) => sourceSuffix(source, partial.has(day)));
    }
    function periodNote(series, points) {
        const partial = new Set(series?.partial);
        const sources = new Set(points.filter((p) => p[1] != null).map((p) => p[2]));
        const source = sources.has('mixed') || (sources.has('log') && sources.size > 1)
            ? 'mixed' : sources.has('log') ? 'log' : '';
        return sourceSuffix(source, points.some((p) => partial.has(p[0]) || p[1] == null));
    }
    function comparable(series, prev) {
        if (!series || series.partial?.length || prev?.partial?.length) return false;
        const points = prev ? [...series.points, ...prev.points] : series.points;
        if (points.some((p) => p[1] == null || p[2] === 'mixed')) return false;
        return !points.some((p) => p[2] === 'log') || points.every((p) => p[2] === 'log');
    }
    function baseOptions(th, unit) {
        return {
            responsive: true, maintainAspectRatio: false, animation: { duration: 250 }, interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { display: false },
                tooltip: {
                    backgroundColor: 'rgba(28,28,28,.94)', titleColor: '#fff', bodyColor: '#fff', padding: 8, cornerRadius: 9,
                    titleFont: { size: 12 }, bodyFont: { size: 12 }, boxWidth: 8, boxHeight: 8, usePointStyle: true,
                    callbacks: { label: (it) => `${it.dataset.label}: ${fmt(it.parsed.y, unit)}${it.dataset.pointNotes?.[it.dataIndex] || (it.dataset.estimated?.[it.dataIndex] ? sourceSuffix('estimate') : '')}` },
                },
            },
            scales: {
                x: { grid: { display: false }, border: { color: th.grid }, ticks: { color: th.mut, font: { size: 10.5 }, maxRotation: 0, autoSkip: true, maxTicksLimit: 8 } },
                y: { grid: { color: th.grid }, border: { display: false }, beginAtZero: true, ticks: { color: th.mut, font: { size: 10.5 }, maxTicksLimit: 6, callback: (v) => fmt(v, unit === 'バイト' ? 'バイト' : unit === '%' ? '%' : '', true) } },
            },
        };
    }
    const legendOn = (th) => ({ display: true, position: 'bottom', labels: { color: th.legend, boxWidth: 8, boxHeight: 8, usePointStyle: true, pointStyle: 'circle', font: { size: 11 }, padding: 10 } });
    function grainEnd(p, grain) {
        const d = p.slice(0, 10);
        if (grain === 'week') return addDays(d, 6);
        if (grain === 'month') { const y = Number(d.slice(0, 4)), m = Number(d.slice(5, 7)); return new Date(Date.UTC(y, m, 0)).toISOString().slice(0, 10); }
        return d;
    }
    function overlayPlugin(periods, notes, first, grain) {
        const cut = (s) => (grain === 'hour' ? s.slice(0, 13) : s.slice(0, 10));
        const indexOf = (stamp) => {
            const key = cut(stamp);
            for (let i = periods.length - 1; i >= 0; i--) if (cut(periods[i]) <= key) return i;
            return -1;
        };
        return {
            id: 'asOverlay',
            beforeDatasetsDraw(chart) {
                const { ctx, chartArea: a, scales: { x } } = chart;
                if (!a || !x || !periods.length) return;
                const th = theme();
                if (first && periods[0].slice(0, 10) < first) {
                    const fi = periods.findIndex((p) => grainEnd(p, grain) >= first);
                    const end = fi < 0 ? a.right : (fi === 0 ? a.left : (x.getPixelForValue(fi - 1) + x.getPixelForValue(fi)) / 2);
                    if (end > a.left + 2) {
                        ctx.save();
                        ctx.fillStyle = th.band;
                        ctx.fillRect(a.left, a.top, end - a.left, a.bottom - a.top);
                        ctx.fillStyle = th.mut; ctx.font = `11px ${CHART_FONT}`; ctx.textAlign = 'center';
                        if (end - a.left > 44) ctx.fillText('計測前', (a.left + end) / 2, a.top + 14);
                        ctx.restore();
                    }
                }
                ctx.save();
                for (const n of notes) {
                    if (cut(n.start) < cut(periods[0])) continue;
                    const i = indexOf(n.start);
                    if (i < 0) continue;
                    const px = x.getPixelForValue(i);
                    ctx.strokeStyle = (KINDS[n.kind] || KINDS.other)[1];
                    ctx.globalAlpha = 0.55; ctx.setLineDash([3, 3]); ctx.lineWidth = 1;
                    ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke();
                }
                ctx.restore();
            },
        };
    }
    function tipTitle(p, grain, notes) {
        if (!p) return '';
        const head = grain === 'week' ? `${p}の週` : grain === 'month' ? p.slice(0, 7) : grain === 'hour' ? p.replace('T', ' ') : p;
        const start = grain === 'hour' ? p.slice(0, 13) : p.slice(0, 10);
        const end = grain === 'hour' ? start : grainEnd(p, grain);
        const hits = (notes || []).filter((n) => { const s = grain === 'hour' ? n.start.slice(0, 13) : n.start.slice(0, 10); return s >= start && s <= end; });
        return [head, ...hits.slice(0, 3).map((n) => `${(KINDS[n.kind] || KINDS.other)[0]}: ${n.title}`)];
    }

    // ---------- カードの外枠 ----------
    function helpText(m) {
        if (!m) return '';
        if (english && logHelp[m.key]) return logHelp[m.key];
        return [m.desc, m.since ? `記録開始: ${m.since}` : '', m.note ? `注意: ${m.note}` : '', m.unit ? `単位: ${m.unit}` : ''].filter(Boolean).join('\n');
    }
    function cardHtml(spec, title, help) {
        return `<section class="as-card${spec.span === 2 ? ' as-span2' : ''}" data-key="${esc(spec.key)}">
            <div class="as-card__head"><h3 class="as-card__title">${esc(title)}</h3>${help ? `<button type="button" class="as-help" data-tip="${esc(help)}" aria-label="説明">?</button>` : ''}
            <div class="as-card__tools"></div></div><div class="as-card__body"><p class="as-empty">読み込み中…</p></div></section>`;
    }
    const seg = (name, value, opts, small) => `<span class="as-seg${small ? ' as-seg--s' : ''}" data-seg="${name}">${opts.map(([v, l]) => `<button type="button" data-v="${esc(v)}"${String(v) === String(value) ? ' class="is-on"' : ''}>${esc(l)}</button>`).join('')}</span>`;
    const copyBtn = english ? '<button type="button" class="as-copy" data-act="copy" data-tip="Copy values and definitions as Markdown">Copy for AI</button>' : '<button type="button" class="as-copy" data-act="copy" data-tip="このカードの数値と定義がMarkdown形式でコピーされます">AI用にコピー</button>';

    function mount(el, config) {
        if (!window.Chart || !el) return null;
        Chart.defaults.font.family = CHART_FONT;
        const chart = new Chart(el, config);
        charts.push(chart);
        return chart;
    }
    function destroyIn(card) {
        charts = charts.filter((c) => { if (card.contains(c.canvas)) { c.destroy(); return false; } return true; });
    }

    function periodValue(kind, values) {
        const vs = values.filter((v) => v != null);
        if (!vs.length) return null;
        if (kind === 'flow' || kind === 'cumulative') return vs.reduce((s, v) => s + v, 0);
        if (kind === 'snapshot') return vs[vs.length - 1];
        return vs.reduce((s, v) => s + v, 0) / vs.length;
    }
    const valueWord = (kind) => (kind === 'flow' || kind === 'cumulative' ? '期間合計' : kind === 'snapshot' ? '最新' : '期間平均');
    function deltaHtml(now, prev, unit) {
        if (now == null || prev == null || prev === 0) return '<span class="as-delta is-flat">前期間 —</span>';
        const r = (now - prev) / Math.abs(prev) * 100;
        const cls = Math.abs(r) < 0.5 ? 'is-flat' : r > 0 ? 'is-up' : 'is-down';
        return `<span class="as-delta ${cls}" data-tip="前期間: ${esc(fmt(prev, unit))}">${r > 0 ? '+' : ''}${nf(r, 1)}%</span>`;
    }
    const fallbackNote = (g) => (g.fallback ? '<p class="as-card__note">1時間ごとの記録がない指標のため、昨日までの日ごとの値を表示しています</p>' : '');
    const allLabelOf = (m) => ((m.kind === 'flow' || m.kind === 'cumulative') && !m.derived ? '合計' : '全体');

    // ---------- 推移のカード ----------
    async function renderLine(card, spec, seq) {
        const m = metricOf(spec.metric);
        if (!m) { card.remove(); return; }
        const cardSeq = (card._seq = (card._seq || 0) + 1);
        const P = period();
        const G = grainFor(m, P);
        const byOpts = (spec.by || []).filter((d) => m.dims.some((x) => x.key === d));
        const saved = Object.prototype.hasOwnProperty.call(S.by, spec.key) ? S.by[spec.key] : (spec.initialBy || '');
        const by = byOpts.includes(saved) || (saved === '' && !spec.fixedBy) ? saved : (spec.initialBy || '');
        const dimLabel = (k) => (english && inLogs() && logDims[k]) || (m.dims.find((x) => x.key === k) || {}).label || k;
        const segOpts = [...(spec.fixedBy ? [] : [['', english && inLogs() ? 'All' : allLabelOf(m)]]), ...byOpts.map((k) => [k, dimLabel(k)])];
        card.querySelector('.as-card__tools').innerHTML = (segOpts.length > 1 ? seg('by', by, segOpts, true) : '') + copyBtn;
        const body = card.querySelector('.as-card__body');

        const canCompare = S.compare && S.range !== 'all' && !by && (!inLogs() ||
            (m.kind === 'flow' && G.grain === 'day' && addDays(P.from, -P.days) >= CAT.logRange.from));
        const [main, prev, notes] = await Promise.all([
            fetchSeries({ metric: m.key, from: G.from, to: G.to, grain: G.grain, by, where: spec.where, top: spec.top || 8 }),
            canCompare ? fetchSeries({ metric: m.key, from: addDays(G.from, -P.days), to: addDays(G.from, -1), grain: G.grain, where: spec.where }) : null,
            fetchNotes(P.from, P.to),
        ]);
        if (seq !== renderSeq || cardSeq !== card._seq) return;
        const series = spec.only && by ? spec.only.map((k) => main.series.find((x) => x.key === k)).filter(Boolean) : main.series;
        card._data = { spec, metric: m, main: { ...main, series }, period: G };
        const periods = series.length ? series[0].points.map((p) => p[0]) : [];
        const hasData = series.some((s) => s.points.some((p) => p[1] != null));
        destroyIn(card);
        if (!hasData) {
            if (english && inLogs()) {
                body.innerHTML = '<p class="as-empty">No records for this period</p>';
                return;
            }
            body.innerHTML = `<p class="as-empty">この期間の記録はありません${main.first ? `（${esc(main.first)}から記録）` : m.since ? `（${esc(m.since)}）` : ''}</p>`;
            return;
        }
        const totalSeries = series.length === 1 && series[0].key === 'total' ? series[0] : null;
        // 率や日別の重複除外数を、分母の異なる週・月の単純平均として表示しない。
        const showTotal = totalSeries && !(inLogs() && (m.kind === 'ratio' || (m.kind === 'distinct' && G.grain !== 'day')));
        const now = showTotal ? periodValue(m.kind, totalSeries.points.map((p) => p[1])) : null;
        const prevNow = prev && prev.series[0] ? periodValue(m.kind, prev.series[0].points.map((p) => p[1])) : null;
        const comparePrev = prev?.series[0] && comparable(totalSeries, prev.series[0]);
        const latestEstimate = totalSeries && m.kind === 'snapshot' && totalSeries.points.filter((p) => p[1] != null).pop()?.[2] === 'estimate';
        const summaryWord = english && inLogs() ? (m.kind === 'flow' ? 'Total' : 'Average') : valueWord(m.kind);
        const nowHtml = showTotal ? `<div class="as-card__now"><b>${fmt(now, m.unit)}</b><span class="as-card__cap">${summaryWord}${latestEstimate ? sourceSuffix('estimate') : periodNote(totalSeries, totalSeries.points)}</span>${prev ? deltaHtml(now, comparePrev ? prevNow : null, m.unit) : ''}</div>` : '';
        const vnotes = visibleNotes(notes);
        body.innerHTML = `${nowHtml}<div class="as-chart${spec.span === 2 ? ' as-chart--l' : ''}"><canvas></canvas></div>${fallbackNote(G)}`;

        const th = theme();
        const additive = ['flow', 'snapshot', 'cumulative'].includes(m.kind) && !m.derived && m.total !== 'none';
        const stacked = !!by && additive && series.length > 1;
        const useBars = m.kind === 'flow' && periods.length <= 45;
        const datasets = series.map((s, i) => {
            const single = series.length === 1;
            const color = s.key === '(other)' ? OTHER_COLOR : (single ? th.accent : PALETTE[i % PALETTE.length]);
            const base = { label: logLabel(s, by), pointNotes: pointNotes(s), data: s.points.map((p) => p[1]), borderColor: color, backgroundColor: color, spanGaps: false };
            if (useBars) return { ...base, type: 'bar', borderRadius: 3, maxBarThickness: 26, stack: stacked ? 's' : undefined, backgroundColor: single ? color + 'e6' : color };
            return { ...base, type: 'line', tension: 0.25, pointRadius: periods.length <= 31 ? 2 : 0, pointHoverRadius: 4, borderWidth: 2, ...estimateStyle(s.points),
                fill: stacked ? (i === 0 ? 'origin' : '-1') : (single ? 'origin' : false),
                backgroundColor: stacked ? color + '5c' : (single ? th.accent + '24' : color) };
        });
        if (comparePrev) {
            const pv = prev.series[0].points.map((p) => p[1]);
            datasets.push({ type: 'line', label: '前期間', pointNotes: pointNotes(prev.series[0]), data: periods.map((_, i) => (i < pv.length ? pv[i] : null)), borderColor: th.mut, borderDash: [4, 4], borderWidth: 1.5, pointRadius: 0, fill: false, tension: 0.25, ...estimateStyle(prev.series[0].points) });
        }
        const o = baseOptions(th, m.unit);
        if (stacked) { o.scales.x.stacked = true; o.scales.y.stacked = true; }
        if (datasets.length > 1) o.plugins.legend = legendOn(th);
        o.plugins.tooltip.callbacks.title = (items) => (items.length ? tipTitle(periods[items[0].dataIndex], G.grain, vnotes) : '');
        mount(body.querySelector('canvas'), { type: useBars ? 'bar' : 'line', data: { labels: periods.map((p) => axisLabel(p, G.grain)), datasets }, options: o, plugins: [overlayPlugin(periods, vnotes, main.first, G.grain)] });
    }

    // ---------- 複数の指標のカード ----------
    async function renderMulti(card, spec, seq) {
        const items = spec.metrics.filter((x) => metricOf(x.metric));
        if (!items.length) { card.remove(); return; }
        const P = period();
        const G = items.every((x) => metricOf(x.metric).hourly) ? grainFor(metricOf(items[0].metric), P) : grainFor(null, P);
        card.querySelector('.as-card__tools').innerHTML = copyBtn;
        const body = card.querySelector('.as-card__body');
        const [results, notes] = await Promise.all([
            Promise.all(items.map((x) => fetchSeries({ metric: x.metric, from: G.from, to: G.to, grain: G.grain, where: x.where }))),
            fetchNotes(P.from, P.to),
        ]);
        if (seq !== renderSeq) return;
        card._data = { spec, multi: results, labels: items.map((x) => x.label || metricOf(x.metric).label), period: G };
        const firstPopulated = results.find((r) => r.series && r.series.length);
        const periods = firstPopulated ? firstPopulated.series[0].points.map((p) => p[0]) : [];
        destroyIn(card);
        if (!results.some((r) => r.series.some((s) => s.points.some((p) => p[1] != null)))) {
            const since = metricOf(items[0].metric).since;
            body.innerHTML = `<p class="as-empty">この期間の記録はありません${since ? `（${esc(since)}）` : ''}</p>`;
            return;
        }
        const vnotes = visibleNotes(notes);
        const firsts = results.map((r) => r.first).filter(Boolean).sort();
        body.innerHTML = `<div class="as-chart${spec.span === 2 ? ' as-chart--l' : ''}"><canvas></canvas></div>${fallbackNote(G)}`;
        const th = theme();
        const datasets = results.map((r, i) => {
            const color = PALETTE[i % PALETTE.length];
            const pts = r.series[0] ? r.series[0].points.map((p) => p[1]) : periods.map(() => null);
            return { label: card._data.labels[i], pointNotes: pointNotes(r.series[0]), data: pts, borderColor: color, backgroundColor: color, tension: 0.25, borderWidth: 2, pointRadius: periods.length <= 31 ? 2 : 0, fill: false, ...estimateStyle(r.series[0]?.points || []) };
        });
        const o = baseOptions(th, spec.unit || metricOf(items[0].metric).unit);
        o.plugins.legend = legendOn(th);
        o.plugins.tooltip.callbacks.title = (it) => (it.length ? tipTitle(periods[it[0].dataIndex], G.grain, vnotes) : '');
        mount(body.querySelector('canvas'), { type: 'line', data: { labels: periods.map((p) => axisLabel(p, G.grain)), datasets }, options: o, plugins: [overlayPlugin(periods, vnotes, firsts[0], G.grain)] });
    }

    // ---------- 発行と消費のカード ----------
    async function renderPair(card, spec, seq) {
        const mi = metricOf(spec.in), mo = metricOf(spec.out);
        if (!mi || !mo) { card.remove(); return; }
        const P = period();
        const G = grainFor(mi, P);
        card.querySelector('.as-card__tools').innerHTML = copyBtn;
        const body = card.querySelector('.as-card__body');
        const [ri, ro, notes] = await Promise.all([
            fetchSeries({ metric: spec.in, from: G.from, to: G.to, grain: G.grain }),
            fetchSeries({ metric: spec.out, from: G.from, to: G.to, grain: G.grain }),
            fetchNotes(P.from, P.to),
        ]);
        if (seq !== renderSeq) return;
        card._data = { spec, multi: [ri, ro], labels: [mi.label, mo.label], period: G };
        destroyIn(card);
        const pi = ri.series[0] ? ri.series[0].points : [], po = ro.series[0] ? ro.series[0].points : [];
        if (!pi.some((p) => p[1] != null) && !po.some((p) => p[1] != null)) {
            body.innerHTML = `<p class="as-empty">この期間の記録はありません${mi.since ? `（${esc(mi.since)}）` : ''}</p>`;
            return;
        }
        const basePts = pi.length ? pi : po;
        const periods = basePts.map((p) => p[0]);
        const vin = pi.length ? pi.map((p) => p[1]) : periods.map(() => null);
        const vout = po.length ? po.map((p) => p[1]) : periods.map(() => null);
        const sumIn = vin.reduce((s, v) => s + (v || 0), 0), sumOut = vout.reduce((s, v) => s + (v || 0), 0);
        const net = sumIn - sumOut;
        body.innerHTML = `<div class="as-card__now as-card__now--pair"><span class="as-card__cap">発行</span><b>${fmt(sumIn, '')}</b><span class="as-card__cap">消費</span><b>${fmt(sumOut, '')}</b><span class="as-card__cap">差し引き</span><b>${(net > 0 ? '+' : '') + fmt(net, '')}</b><span class="as-card__cap">${esc(spec.unit)}・期間合計</span></div><div class="as-chart${spec.span === 2 ? ' as-chart--l' : ''}"><canvas></canvas></div>${fallbackNote(G)}`;
        const th = theme();
        const vnotes = visibleNotes(notes);
        const o = baseOptions(th, spec.unit);
        o.plugins.legend = legendOn(th);
        o.scales.x.stacked = true;
        o.scales.y.beginAtZero = false;
        o.plugins.tooltip.callbacks.label = (it) => `${it.dataset.label}: ${fmt(it.dataset.label === '差し引き' ? it.parsed.y : Math.abs(it.parsed.y), spec.unit)}`;
        o.plugins.tooltip.callbacks.title = (it) => (it.length ? tipTitle(periods[it[0].dataIndex], G.grain, vnotes) : '');
        const firsts = [ri.first, ro.first].filter(Boolean).sort();
        mount(body.querySelector('canvas'), {
            type: 'bar',
            data: {
                labels: periods.map((p) => axisLabel(p, G.grain)),
                datasets: [
                    { type: 'bar', label: '発行', data: vin, backgroundColor: IN_COLOR + 'e6', borderRadius: 3, maxBarThickness: 26, stack: 's' },
                    { type: 'bar', label: '消費', data: vout.map((v) => (v == null ? null : -v)), backgroundColor: OUT_COLOR + 'e6', borderRadius: 3, maxBarThickness: 26, stack: 's' },
                    { type: 'line', label: '差し引き', data: vin.map((v, i) => (v == null && vout[i] == null ? null : (v || 0) - (vout[i] || 0))), borderColor: th.accent, backgroundColor: th.accent, borderWidth: 2, pointRadius: 0, tension: 0.25 },
                ],
            },
            options: o, plugins: [overlayPlugin(periods, vnotes, firsts[0], G.grain)],
        });
    }

    // ---------- 分布のカード（最新日） ----------
    const BUCKETS = [[0, 0], [1, 1], [2, 2], [3, 3], [4, 4], [5, 5], [6, 10], [11, 20], [21, 50], [51, 100], [101, Infinity]];
    function bucketRows(rows) {
        const numeric = rows.every((r) => /^\d+$/.test(r.key));
        if (!numeric || rows.length <= 12) return null;
        return BUCKETS.map(([lo, hi]) => ({
            key: String(lo), label: lo === hi ? String(lo) : hi === Infinity ? `${lo}以上` : `${lo}〜${hi}`,
            v: rows.filter((r) => Number(r.key) >= lo && Number(r.key) <= hi).reduce((s, r) => s + r.v, 0),
        })).filter((r) => r.v > 0);
    }
    async function renderDist(card, spec, seq) {
        const m = metricOf(spec.metric);
        if (!m) { card.remove(); return; }
        card.querySelector('.as-card__tools').innerHTML = copyBtn;
        const body = card.querySelector('.as-card__body');
        const to = lastFullDay(period());
        const res = await fetchSeries({ metric: m.key, from: addDays(to, -6), to, grain: 'day', by: m.dims[0].key, top: 100 });
        if (seq !== renderSeq) return;
        // まず全系列から最新日を確定し、その日の値だけを採用する（過去日に消えた項目を混ぜない）
        let latestDay = null;
        for (const s of res.series) {
            for (const p of s.points) {
                if (p[1] != null && (!latestDay || p[0] > latestDay)) latestDay = p[0];
            }
        }
        let rows = [];
        if (latestDay) {
            rows = res.series
                .filter((s) => s.key !== '(other)')
                .map((s) => {
                    const pt = s.points.find((p) => p[0] === latestDay && p[1] != null);
                    return pt ? { label: s.label, key: s.key, v: pt[1] } : null;
                })
                .filter(Boolean);
        }
        card._data = { spec, metric: m, main: res, distDay: latestDay, distRows: rows };
        if (!rows.length) { body.innerHTML = `<p class="as-empty">記録がありません${m.since ? `（${esc(m.since)}）` : ''}</p>`; return; }
        if (spec.sort === 'value') rows.sort((a, b) => b.v - a.v);
        else rows.sort((a, b) => (Number(a.key) - Number(b.key)) || String(a.key).localeCompare(String(b.key)));
        rows = bucketRows(rows) || rows;
        card._data.distRows = rows;
        const max = Math.max(...rows.map((r) => r.v)) || 1;
        const total = rows.reduce((s, r) => s + r.v, 0) || 1;
        body.innerHTML = `<p class="as-card__cap">${esc(latestDay || '')}時点${m.desc ? ' / ' + esc(m.desc) : ''}</p><ul class="as-bars">${rows.slice(0, 24).map((r) => `<li><span data-tip="${esc(r.label)}">${esc(r.label)}</span><i style="width:${(r.v / max * 100).toFixed(1)}%"></i><b data-tip="${nf(r.v / total * 100, 1)}%">${esc(fmt(r.v, m.unit === 'バイト' ? 'バイト' : ''))}</b></li>`).join('')}</ul>`;
    }

    // ---------- 概要 ----------
    async function renderTiles(card, spec, seq) {
        card.querySelector('.as-card__head').remove();
        card.classList.add('as-card--bare');
        const body = card.querySelector('.as-card__body');
        const P = period();
        const tiles = TILES.filter((t) => metricOf(t.metric));
        body.innerHTML = `<div class="as-tiles">${tiles.map((t, i) => `<button type="button" class="as-tile" data-tile="${i}"><span class="as-tile__label">${esc(t.label || metricOf(t.metric).label)}</span><span class="as-tile__value">…</span><span class="as-tile__foot"></span><span class="as-tile__spark"><canvas></canvas></span></button>`).join('')}</div>`;
        const th = theme();
        const to = lastFullDay(P);
        const from = addDays(to, -(P.days - 1));
        const withPrev = S.range !== 'all';
        const fetchFrom = withPrev ? addDays(from, -P.days) : from;
        await Promise.all(tiles.map(async (t, i) => {
            const m = metricOf(t.metric);
            const el = body.querySelector(`[data-tile="${i}"]`);
            let res;
            try { res = await fetchSeries({ metric: t.metric, from: fetchFrom, to, grain: 'day', where: t.where }); } catch (e) {
                if (seq === renderSeq && el) el.querySelector('.as-tile__value').textContent = '—';
                return;
            }
            if (seq !== renderSeq) return;
            const pts = res.series[0] ? res.series[0].points : [];
            const cur = withPrev ? pts.slice(-P.days) : pts;
            const prev = withPrev ? pts.slice(0, Math.max(0, pts.length - P.days)) : [];
            const now = periodValue(m.kind, cur.map((p) => p[1]));
            const before = withPrev ? periodValue(m.kind, prev.map((p) => p[1])) : null;
            const partial = res.first && res.first > from;
            const note = periodNote(res.series[0], cur);
            const safePrev = comparable(res.series[0]);
            const plainUnit = m.unit && !['%', 'バイト', '秒', '分', 'ミリ秒'].includes(m.unit);
            const num = now != null && Math.abs(now) >= 10000 ? nf(now / 10000, Math.abs(now) >= 1000000 ? 0 : 1) + '万' : fmt(now, '', false);
            const valueEl = el.querySelector('.as-tile__value');
            valueEl.innerHTML = plainUnit ? `${esc(num)}<small>${esc(m.unit)}</small>` : esc(fmt(now, m.unit, true));
            const footLeft = !withPrev ? '' : (partial ? `<span class="as-card__cap">${esc(res.first.slice(5).replace('-', '/'))}〜</span>` : deltaHtml(now, safePrev ? before : null, m.unit));
            el.querySelector('.as-tile__foot').innerHTML = footLeft + `<span class="as-card__cap">${valueWord(m.kind)}${note}</span>`;
            el.dataset.tip = [plainUnit && now != null && Math.abs(now) >= 10000 ? fmt(now, m.unit) : '', helpText(m)].filter(Boolean).join('\n');
            el.dataset.tab = m.tab;
            mount(el.querySelector('canvas'), {
                type: 'line', data: { labels: cur.map((p) => p[0]), datasets: [{ data: cur.map((p) => p[1]), borderColor: th.accent, borderWidth: 1.6, pointRadius: 0, tension: 0.3, fill: 'origin', backgroundColor: th.accent + '26' }] },
                options: { responsive: true, maintainAspectRatio: false, animation: false, events: [], plugins: { legend: { display: false }, tooltip: { enabled: false } }, scales: { x: { display: false }, y: { display: false, beginAtZero: m.kind !== 'snapshot' } } },
            });
        }));
    }
    async function renderMovers(card, spec, seq) {
        const body = card.querySelector('.as-card__body');
        const to = lastFullDay(period());
        const from = addDays(to, -34);
        const list = MOVER_METRICS.filter((k) => metricOf(k));
        const rows = (await Promise.all(list.map(async (k) => {
            try {
                const res = await fetchSeries({ metric: k, from, to, grain: 'day' });
                if (!res.first || res.first > from || !res.series || !res.series[0]) return null;
                if (!comparable(res.series[0])) return null;
                const vals = res.series[0].points.map((p) => p[1]);
                const recent = vals.slice(-7), base = vals.slice(0, 28);
                const a = recent.reduce((s, v) => s + v, 0) / 7, b = base.reduce((s, v) => s + v, 0) / 28;
                if (!b || Math.max(a, b) < 3) return null;
                const m = metricOf(k);
                return { key: k, label: m.label, unit: m.unit, tab: m.tab, a, b, r: (a - b) / b * 100 };
            } catch (e) { return null; }
        }))).filter((r) => r && Math.abs(r.r) >= 10).sort((x, y) => Math.abs(y.r) - Math.abs(x.r)).slice(0, 8);
        if (seq !== renderSeq) return;
        card._data = { spec, movers: rows, moversTo: to };
        card.querySelector('.as-card__tools').innerHTML = copyBtn;
        body.innerHTML = rows.length
            ? `<p class="as-card__cap">${esc(to.replace(/-/g, '/'))}までの7日間と直前4週間の1日平均を比較（±10%以上・1日平均3以上）</p><ul class="as-movers">${rows.map((r) => `<li data-tab="${esc(r.tab)}"><span class="as-movers__name">${esc(r.label)}</span><span class="as-movers__vals">${fmt(r.b, '')} → ${fmt(r.a, '')}</span>${deltaHtml(r.a, r.b, r.unit)}</li>`).join('')}</ul>`
            : '<p class="as-empty">大きく変動した指標はありません</p>';
    }

    // ---------- 注釈 ----------
    const toLocalInput = (stamp) => (stamp ? stamp.slice(0, 16) : '');
    function noteForm(n) {
        const kinds = Object.entries(KIND_NAMES).map(([k, label]) => `<option value="${k}"${(n ? n.kind : 'game_update') === k ? ' selected' : ''}>${label}</option>`).join('');
        const now = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 16);
        return `<form class="as-form" data-note-form${n ? ` data-id="${n.id}"` : ''}>
            <label>種類<select name="kind">${kinds}</select></label>
            <div class="as-form__row">
                <label>開始<input type="datetime-local" name="start" required value="${esc(n ? toLocalInput(n.start) : now)}"></label>
                <label>終了（任意）<input type="datetime-local" name="end" value="${esc(n ? toLocalInput(n.end) : '')}"></label>
            </div>
            <label class="as-form__wide">タイトル<input type="text" name="title" maxlength="200" required value="${esc(n ? n.title : '')}" placeholder="例: ブロスタアップデート（新キャラ追加）"></label>
            <label class="as-form__wide">詳細（任意）<textarea name="detail" rows="2" maxlength="2000">${esc(n ? n.detail || '' : '')}</textarea></label>
            <div class="as-form__actions">${n ? '<button type="button" class="as-copy as-form__danger" data-act="note-delete">削除</button>' : ''}<span class="as-form__msg" aria-live="polite"></span>
            <button type="button" class="as-copy" data-act="note-cancel">キャンセル</button><button type="submit" class="as-btn">${n ? '保存' : '追加'}</button></div></form>`;
    }
    async function renderNotes(card, spec, seq) {
        const P = period();
        const body = card.querySelector('.as-card__body');
        const notes = await fetchNotes(P.from, P.to);
        if (seq !== renderSeq) return;
        card._data = { spec, notes, period: P };
        const counts = {};
        notes.forEach((n) => { counts[n.kind] = (counts[n.kind] || 0) + 1; });
        const kinds = Object.keys(KINDS).filter((k) => counts[k]);
        const chips = `<div class="as-kinds">${kinds.map((k) => `<button type="button" data-kind="${k}" class="${S.kinds[k] !== false ? 'is-on' : ''}" aria-pressed="${S.kinds[k] !== false}"><i style="background:${KINDS[k][1]}"></i>${KINDS[k][0]} ${counts[k]}</button>`).join('')}</div>`;
        card.querySelector('.as-card__tools').innerHTML = (CAT.canAnnotate ? '<button type="button" class="as-copy" data-act="note-add">注釈を追加</button>' : '') + copyBtn;
        const shown = visibleNotes(notes).slice().reverse();
        const row = (n) => {
            const [label, color] = KINDS[n.kind] || KINDS.other;
            const edit = CAT.canAnnotate && n.source === 'manual' ? `<button type="button" class="as-note-edit" data-act="note-edit" data-id="${n.id}">編集</button>` : '';
            return `<li><time>${esc(n.start.slice(5, 10).replace('-', '/'))}${n.end ? '〜' + esc(n.end.slice(5, 10).replace('-', '/')) : ''}</time><span><span class="as-kind" style="background:${color}">${label}</span>${esc(n.title)}${n.detail ? ` <button type="button" class="as-help" data-tip="${esc(n.detail)}" aria-label="詳細">i</button>` : ''}${edit}</span></li>`;
        };
        body.innerHTML = `<div data-note-slot></div>${chips}<p class="as-card__note">非表示にした種類はグラフの縦線にも表示されません</p><ul class="as-notes">${shown.map(row).join('') || '<li><span></span><span>この期間の注釈はありません</span></li>'}</ul>`;
    }
    async function postJson(url, data) {
        return getJson(url, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(data) });
    }
    async function submitNote(form) {
        const msg = form.querySelector('.as-form__msg');
        const data = Object.fromEntries(new FormData(form).entries());
        if (form.dataset.id) data.id = Number(form.dataset.id);
        msg.textContent = '保存中…';
        try {
            await postJson(API.noteSave, data);
            notesCache = null;
            render();
        } catch (e) { msg.textContent = e.message; }
    }
    async function deleteNote(form) {
        if (!window.confirm('この注釈を削除しますか？')) return;
        const msg = form.querySelector('.as-form__msg');
        try {
            await postJson(API.noteDelete, { id: Number(form.dataset.id) });
            notesCache = null;
            render();
        } catch (e) { msg.textContent = e.message; }
    }

    // ---------- 定義の一覧にあってカードの無い指標（タブの最後に汎用のカードで出す） ----------
    function genericCards(tab, used) {
        return Object.values(CAT.metrics).filter((m) => m.tab === tab && !m.key.startsWith('log.') && !m.hidden && !used.has(m.key)).map((m) => {
            const dims = m.dims.map((d) => d.key);
            if (dims[0] === 'n') return { type: 'dist', metric: m.key };
            if (m.derived && dims[0] === 'q') return L(m.key, { by: dims.slice(1) });
            if (m.total === 'none') return L(m.key, { by: dims.slice(0, 2), initialBy: dims[0], fixedBy: true });
            return L(m.key, { by: dims.filter((d) => d !== 'bucket').slice(0, 3) });
        });
    }

    // ---------- 全体 ----------
    function cardsOf(tab) {
        if (inLogs()) return LOG_CARDS[tab].map(c => ({ ...c, key: c.metric, title: english ? logTitles[c.metric] : null }));
        const list = (TAB_CARDS[tab] || []).slice();
        if (tab !== 'overview') {
            const used = new Set();
            list.forEach((c) => { if (c.metric) used.add(c.metric); (c.metrics || []).forEach((x) => used.add(x.metric)); if (c.in) { used.add(c.in); used.add(c.out); } });
            list.push(...genericCards(tab, used));
        }
        return list.map((c, i) => ({ ...c, key: c.key || `${tab}:${c.type}:${c.metric || i}` }));
    }
    const RENDER = { line: renderLine, multi: renderMulti, pair: renderPair, dist: renderDist, tiles: renderTiles, movers: renderMovers, notes: renderNotes };
    function renderCard(card, spec, seq) {
        RENDER[spec.type](card, spec, seq).catch((e) => {
            if (seq === renderSeq && card.isConnected) card.querySelector('.as-card__body').innerHTML = `<p class="as-empty">${esc(e.message)}</p>`;
        });
    }
    function render() {
        renderSeq++;
        const seq = renderSeq;
        charts.forEach((c) => c.destroy());
        charts = [];
        renderControls();
        const P = period();
        const report = root.querySelector('a[download="stats-report.md"]');
        if (report) {
            if (!report.dataset.live) {
                report.dataset.live = report.href;
                report.dataset.liveLabel = report.textContent;
            }
            report.hidden = !!inLogs() && P.days > 90;
            report.href = inLogs() ? report.dataset.live + '?from=' + P.from + '&to=' + P.to : report.dataset.live;
            report.textContent = inLogs() ? (english ? 'Report for this period (Markdown)' : '選択期間のレポート（Markdown）') : report.dataset.liveLabel;
        }
        root.querySelector('[data-ctl="label"]').textContent = english && inLogs() ? `${P.from} – ${P.to} (${P.grain})` : `${P.from.replace(/-/g, '/')}〜${P.to.replace(/-/g, '/')}（${grainWord[P.grain]}）`;
        const body = root.querySelector('.as-body');
        const cards = cardsOf(S.tab).filter((c) => !c.metric || metricOf(c.metric));
        body.innerHTML = `<div class="as-grid">${cards.map((c) => {
            const m = c.metric ? metricOf(c.metric) : null;
            const title = c.title || (m ? m.label : c.type === 'movers' ? '変動が大きい指標' : c.type === 'notes' ? '注釈' : '');
            const help = m ? helpText(m) : c.type === 'pair' ? helpText(metricOf(c.in)) : '';
            return cardHtml(c, title, help);
        }).join('')}</div>`;
        body.querySelectorAll('.as-card').forEach((el, i) => renderCard(el, cards[i], seq));
    }
    function renderTabs() {
        const nav = root.querySelector('.as-tabs');
        nav.querySelectorAll('.gtab').forEach((b) => b.remove());
        nav.insertAdjacentHTML('beforeend', CAT.tabs.map((t) => `<button type="button" class="gtab${t.key === S.tab ? ' is-active' : ''}" data-tab="${esc(t.key)}">${esc(t.label)}</button>`).join(''));
        if (window.biGlassTabs) window.biGlassTabs.refresh();
    }
    function renderControls() {
        if (sourcePanel) {
            sourcePanel.hidden = !hasLogs();
            sourcePanel.querySelectorAll('button').forEach(b => {
                const selected = b.dataset.v === (inLogs() ? 'log' : 'live');
                b.classList.toggle('is-on', selected);
                b.setAttribute('aria-pressed', String(selected));
            });
            sourcePanel.querySelector('small').hidden = !inLogs();
            logEnd.parentElement.hidden = !inLogs() || S.range === 'all';
        }
        if (S.grain === 'hour' && !hourlyAllowed() && !inLogs()) S.grain = 'auto';
        root.querySelector('[data-ctl="range"]').outerHTML = seg('range', S.range, english && inLogs() ? [[7,'7d'],[30,'30d'],[90,'90d'],[365,'1y'],['all','All']] : RANGES).replace('class="as-seg"', 'class="as-seg" data-ctl="range"');
        root.querySelector('[data-ctl="grain"]').outerHTML = seg('grain', inLogs() && S.grain === 'hour' ? 'auto' : S.grain, grainOptions()).replace('class="as-seg"', 'class="as-seg" data-ctl="grain"');
        const isOverview = S.tab === 'overview';
        const P = period();
        root.querySelector('[data-ctl="grain"]').hidden = isOverview;
        root.querySelector('[data-ctl="compare-wrap"]').hidden = isOverview || S.range === 'all' ||
            (inLogs() && (P.grain !== 'day' || addDays(P.from, -P.days) < CAT.logRange.from));
        root.querySelector('[data-ctl="compare"]').checked = !!S.compare;
    }
    function setTab(tab) {
        if (!CAT.tabs.some((t) => t.key === tab)) tab = 'overview';
        S.tab = tab; save();
        root.querySelectorAll('.as-tabs .gtab').forEach((b) => b.classList.toggle('is-active', b.dataset.tab === tab));
        const active = root.querySelector('.as-tabs .gtab.is-active');
        if (active && active.scrollIntoView) active.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        if (window.biGlassTabs) window.biGlassTabs.scrollToTop(root.querySelector('.as-tabs'));
        render();
    }

    // ---------- AI用にコピー ----------
    function cardMarkdown(card) {
        const d = card._data;
        if (!d) return '';
        const P = d.period || period();
        const lines = [];
        const title = card.querySelector('.as-card__title').textContent;
        lines.push(`### ${title}`);
        if (d.distDay) {
            lines.push(`- 時点: ${d.distDay}（JST）`);
        } else if (d.moversTo) {
            lines.push(`- 対象: ${d.moversTo}までの7日間と直前4週間の1日平均比較（JST）`);
        } else {
            lines.push(`- 期間: ${P.from}〜${P.to}（${grainWord[P.grain]}）。日付基準はJST。データ種別: live＝日次/毎時集計 / db＝DB集計 / log＝ログ復元 / mixed＝集計元が混在 / estimate＝推計 / fill＝記録開始後の0件補完`);
        }
        const def = (m) => { if (m) lines.push(`- ${m.key}: ${m.desc || m.label}（単位: ${m.unit || 'なし'}・種類: ${m.kind}）${m.since ? ' 記録開始: ' + m.since : ''}${m.note ? ' 注意: ' + m.note : ''}`); };
        const table = (series, labels) => {
            const firstPop = series.find((s) => s.points && s.points.length);
            if (!firstPop) return;
            const periods = firstPop.points.map((p) => p[0]);
            lines.push('', `| 期間 | ${labels.join(' | ')} |`, `|---|${labels.map(() => '---').join('|')}|`);
            periods.forEach((p, i) => {
                const row = series.map((s) => {
                    const point = s.points?.[i];
                    if (point?.[1] == null) return '';
                    return `${point[1]}${sourceSuffix(point[2], s.partial?.includes(p))}`;
                });
                if (row.some((v) => v !== '')) lines.push(`| ${p} | ${row.join(' | ')} |`);
            });
        };
        if (d.distRows) {
            def(d.metric);
            lines.push('', '| 項目 | 値 |', '|---|---|');
            d.distRows.forEach((r) => lines.push(`| ${r.label} | ${r.v} |`));
        } else if (d.multi) {
            (d.spec.metrics || [{ metric: d.spec.in }, { metric: d.spec.out }]).forEach((x) => def(metricOf(x.metric)));
            table(d.multi.map((r) => r.series[0] || { points: [] }), d.labels);
        } else if (d.main) {
            def(d.metric);
            if (d.main.by || d.main.where.length) lines.push(`- 内訳: ${d.main.by || 'なし'}${d.main.where.length ? '・絞り込み: ' + d.main.where.map((w) => w.join('=')).join(',') : ''}`);
            table(d.main.series, d.main.series.map((s) => s.label));
        } else if (d.movers) {
            lines.push('', '| 指標 | 直前4週間の1日平均 | 直近7日間の1日平均 | 変化 |', '|---|---|---|---|');
            d.movers.forEach((r) => lines.push(`| ${r.label} (${r.key}) | ${r.b.toFixed(1)} | ${r.a.toFixed(1)} | ${r.r.toFixed(1)}% |`));
        } else if (d.notes) {
            visibleNotes(d.notes).forEach((n) => lines.push(`- ${n.start}${n.end ? '〜' + n.end : ''} [${n.kind}] ${n.title}${n.detail ? ' — ' + n.detail.replace(/\n/g, ' ') : ''}`));
        }
        return lines.join('\n') + '\n';
    }

    // ---------- 操作 ----------
    root.addEventListener('click', (e) => {
        const tab = e.target.closest('.as-tabs .gtab');
        if (tab) { setTab(tab.dataset.tab); return; }
        const jump = e.target.closest('.as-tile, .as-movers li');
        if (jump && jump.dataset.tab) { setTab(jump.dataset.tab); return; }
        const b = e.target.closest('[data-seg] button');
        if (b) {
            const name = b.parentElement.dataset.seg, v = b.dataset.v;
            if (name === 'source') { useLogs = v === 'log'; render(); return; }
            if (name === 'range') { S.range = v === 'all' ? 'all' : Number(v); save(); render(); return; }
            if (name === 'grain') { S.grain = v; save(); render(); return; }
            if (name === 'by') {
                const card = b.closest('.as-card');
                S.by[card.dataset.key] = v; save();
                const spec = cardsOf(S.tab).find((c) => c.key === card.dataset.key);
                b.parentElement.querySelectorAll('button').forEach((x) => x.classList.toggle('is-on', x === b));
                if (spec) renderCard(card, spec, renderSeq);
                return;
            }
        }
        const kind = e.target.closest('[data-kind]');
        if (kind) { S.kinds[kind.dataset.kind] = S.kinds[kind.dataset.kind] === false; save(); render(); return; }
        const act = e.target.closest('[data-act]');
        if (!act) return;
        const card = act.closest('.as-card');
        if (act.dataset.act === 'copy') {
            const text = cardMarkdown(card);
            if (!text) return;
            const onError = () => {
                act.textContent = english ? 'Copy failed' : 'コピーに失敗しました';
                setTimeout(() => { act.textContent = english ? 'Copy for AI' : 'AI用にコピー'; }, 1800);
            };
            if (!navigator.clipboard || !navigator.clipboard.writeText) { onError(); return; }
            navigator.clipboard.writeText(text).then(() => {
                act.classList.add('is-done'); act.textContent = english ? 'Copied' : 'コピーしました';
                setTimeout(() => { act.classList.remove('is-done'); act.textContent = english ? 'Copy for AI' : 'AI用にコピー'; }, 1600);
            }).catch(onError);
        } else if (act.dataset.act === 'note-add' || act.dataset.act === 'note-edit') {
            const note = act.dataset.id ? (card._data.notes || []).find((n) => String(n.id) === act.dataset.id) : null;
            const slot = card.querySelector('[data-note-slot]');
            slot.innerHTML = noteForm(note);
            const first = slot.querySelector('input[name="title"]');
            if (first) first.focus();
        } else if (act.dataset.act === 'note-cancel') {
            card.querySelector('[data-note-slot]').innerHTML = '';
        } else if (act.dataset.act === 'note-delete') {
            deleteNote(act.closest('form'));
        }
    });
    root.addEventListener('submit', (e) => {
        const form = e.target.closest('[data-note-form]');
        if (!form) return;
        e.preventDefault();
        submitNote(form);
    });
    logEnd?.addEventListener('change', () => {
        if (!logEnd.value || !logEnd.validity.valid) { logEnd.value = logEnd.defaultValue; return; }
        logEnd.defaultValue = logEnd.value;
        render();
    });
    root.querySelector('[data-ctl="compare"]').addEventListener('change', (e) => { S.compare = e.target.checked; save(); render(); });

    // [この部分は公開用リポジトリでは非公開にされています]

    // ---------- 開始 ----------
    getJson(API.catalog).then((cat) => {
        if (logEnd && cat.log_range) {
            logEnd.min = cat.log_range.from;
            logEnd.max = logEnd.defaultValue = logEnd.value = cat.log_range.to;
        }
        CAT = { logRange: cat.log_range, tabs: cat.tabs, metrics: Object.fromEntries(cat.metrics.map((m) => [m.key, m])), canAnnotate: !!cat.can_annotate };
        if (!CAT.tabs.some((t) => t.key === S.tab)) S.tab = 'overview';
        renderTabs();
        render();
    }).catch((e) => { root.querySelector('.as-body').innerHTML = `<p class="as-empty">${esc(e.message)}</p>`; });

    // ダークモード切替時にグラフ配色を再描画
    let wasDark = document.documentElement.classList.contains('dark');
    new MutationObserver(() => {
        const dark = document.documentElement.classList.contains('dark');
        if (dark !== wasDark) { wasDark = dark; if (CAT) render(); }
    }).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
})();
