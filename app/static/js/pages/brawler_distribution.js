/* /app/static/js/pages/brawler_distribution.js */
// キャラクター各種データ分布（/stats/brawler_stats_distribution）。
// 評価は、サーバーから受け取った上位%ごとの目標値から求める（プロフィールの評価と同じ値を使うので、結果も同じになる）。
(function () {
    'use strict';

    const root = document.getElementById('brawler-dist');
    if (!root) return;
    const config = JSON.parse(document.getElementById('brawler-dist-config').textContent);
    const { lang, percents, grades, icons, rankIcons } = config;
    const ja = lang === 'ja';
    const $ = (name) => root.querySelector(`[data-bd="${name}"]`);
    const el = { select: $('select'), portrait: $('portrait'), metrics: $('metrics'), body: $('body'), meta: $('meta'), mineRow: $('mine-row'), ranking: $('ranking'), guide: $('guide') };

    const RATED = ['highest_trophies', 'trophies', 'max_win_streak'];
    const ROW_CLASS = { highest_trophies: 'player-dist-row--blue', trophies: 'player-dist-row--yellow', max_win_streak: 'brawler-dist-row--streak' };
    const GRADE_COLORS = { SS: '#fd33d8', 'S+': '#fd3387', S: '#fd3333', 'S-': '#fd7033', 'A+': '#fdd533', A: '#fde933', 'A-': '#dffd33', 'B+': '#87fd33', B: '#33fd84', 'B-': '#33fdba', 'C+': '#33fdfd', C: '#33e2fd', 'C-': '#33cbfd', 'D+': '#33adfd', D: '#337dfd', 'D-': '#3351fd' };
    const COMPACT_PERCENTS = [.1, .5, 1, 2, 5, 10, 15, 20, 25, 32, 40, 50];
    const EXPANDED_PERCENTS = [.01, .02, .05, .1, .2, .3, .5, 1, 1.5, 2, 3, 4, 5, 7, 10, 12, 15, 18, 20, 25, 28, 32, 36, 40, 45, 50, 55, 60, 65, 70, 75, 80, 90];
    const STREAK_VALUES = [100, 80, 60, 50, 40, 35, 30, 25, 20, 18, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1];
    const percentIndex = new Map(percents.map((p, i) => [Math.round(p * 100), i]));

    const state = {
        id: config.brawlerId,
        metric: config.metric,
        mode: 'percent',
        expanded: false,
        value: null, // 調べる値
        touched: false, // 本人が値を選んだか（選ぶまでは、自分の値が届いたらそれに合わせる）
        accounts: config.accounts,
        account: window.BIPlayerAccount ? window.BIPlayerAccount.load(config.accounts) : '',
        mine: null, // { キャラID: [指標ごとの値] }。取れていなければ null
        refreshing: false,
    };
    const details = new Map();
    if (config.detail) details.set(state.id, config.detail);

    const format = (n) => Number(n).toLocaleString('en-US');
    const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const formatPercent = (p) => (p < 1 ? p.toFixed(2) : p < 10 ? p.toFixed(1) : String(Math.round(p))) + '%';
    const chip = (grade) => `<span class="stats-table-rating-grade${grade === '-' ? '' : ` stats-table-rating-grade--${grade}`}">${grade}</span>`;

    // ---------- 評価（services/brawler_rating_service.py と同じ決め方） ----------
    const gradeOf = (percent) => (percent == null ? '-' : grades.find(([, limit]) => percent <= limit)[0]);
    const targetOf = (data, percent) => data.targets[percentIndex.get(Math.round(percent * 100))];

    function percentOf(data, floor, value) {
        if (value <= 0) return null;
        let left = 0;
        let right = data.targets.length - 1;
        let result = percents[right];
        while (left <= right) {
            const mid = (left + right) >> 1;
            if (value >= data.targets[mid]) {
                result = percents[mid];
                right = mid - 1;
            } else {
                left = mid + 1;
            }
        }
        return Math.max(result, floor);
    }

    function nextGrade(data, floor, value, percent) {
        const current = percent == null ? grades.length : grades.findIndex(([, limit]) => percent <= limit);
        for (let i = current - 1; i >= 0 && grades[i][1] >= floor; i--) {
            const target = targetOf(data, grades[i][1]);
            if (target > value) return { grade: gradeOf(percentOf(data, floor, target)), diff: target - value };
        }
        return null;
    }

    // ---------- 自分の値 ----------
    const mineSwitch = root.querySelector('#distMineCheckbox');
    const showMine = () => config.hasMainAccount && mineSwitch.checked;

    function myValue() {
        const values = showMine() && state.mine ? state.mine[state.id] : null;
        return values ? values[config.valueOrder.indexOf(state.metric)] : null;
    }

    function drawMineRow(pending) {
        el.mineRow.hidden = pending;
        el.mineRow.classList.toggle('ranked-dist-mine-check--disabled', !config.hasMainAccount);
        const unowned = showMine() && state.mine && !state.mine[state.id];
        root.querySelectorAll('[data-bd-refresh]').forEach((node) => { node.hidden = !showMine() || unowned; });
        root.querySelectorAll('.ranked-dist-mine-check__refresh').forEach((node) => node.classList.toggle('is-refreshing', state.refreshing));
        $('unowned').hidden = !unowned;
    }

    async function loadMine(refresh) {
        if (!config.hasMainAccount) return;
        const account = state.account;
        const params = new URLSearchParams();
        if (refresh) params.set('refresh', '1');
        if (account) params.set('tag', account);
        state.refreshing = true;
        drawMineRow(el.mineRow.hidden);
        let loaded = false;
        try {
            const res = await fetch(`${config.mineUrl}?${params}`, { credentials: 'same-origin' });
            const data = res.ok ? await res.json() : null;
            if (account !== state.account) return;
            if (data && data.available) {
                state.mine = data.values;
                loaded = true;
            } else if (data && !refresh) {
                state.mine = null;
            }
        } catch (e) {
            // 失敗したときは直前の値を残す
        } finally {
            if (account === state.account) state.refreshing = false;
        }
        if (account !== state.account) return;
        // 保存済みの所持キャラがないアカウントは、1回だけ最新の情報を取りに行く
        if (!loaded && !refresh) {
            loadMine(true);
            return;
        }
        if (!state.touched) state.value = null;
        draw();
    }

    // ---------- 描画 ----------
    let moveCursor = null;

    function result(data, floor) {
        const percent = percentOf(data, floor, state.value);
        const next = nextGrade(data, floor, state.value, percent);
        const top = percent == null ? '-' : `<small>${ja ? '上位' : 'Top '}</small>${formatPercent(percent)}`;
        const sub = next
            ? (ja ? `${next.grade}まであと<b>${format(next.diff)}</b>` : `<b>${format(next.diff)}</b> to ${next.grade}`)
            : (ja ? '最高評価' : 'Highest rating');
        $('result').innerHTML = `<span class="brawler-dist-find__top">${chip(gradeOf(percent))}<b>${top}</b></span><span class="brawler-dist-find__sub">${sub}</span>`;
    }

    function drawGraph(data, floor, animate) {
        const streak = state.metric === 'max_win_streak';
        moveCursor = window.biDistGraph($('graph'), {
            bins: data.bins,
            step: data.step,
            end: data.end,
            tick: streak ? 10 : 500,
            round: streak ? 1 : 10,
            color: (value) => GRADE_COLORS[gradeOf(percentOf(data, floor, value))],
            mine: myValue(),
            value: state.value,
            labels: { mine: ja ? 'あなた' : 'You', graph: ja ? '分布のグラフ' : 'Distribution graph' },
            animate,
            onPick(value) {
                state.value = value;
                state.touched = true;
                $('value').value = value;
                result(data, floor);
            },
        });
    }

    function drawList(data, floor) {
        const rows = [];
        if (state.mode === 'percent') {
            let previous = null;
            (state.expanded ? EXPANDED_PERCENTS : COMPACT_PERCENTS).forEach((percent) => {
                if (percent < floor) return;
                const value = targetOf(data, percent);
                if (value <= 0 || value === previous) return; // 同点が多く目標が同じ行は、上の行にまとめる
                previous = value;
                rows.push({ percent, value, grade: gradeOf(percent) });
            });
        } else {
            const top = Math.floor(targetOf(data, floor) / 250);
            const values = state.metric === 'max_win_streak' ? STREAK_VALUES : Array.from({ length: top }, (_, i) => (top - i) * 250);
            values.forEach((value) => {
                const percent = percentOf(data, floor, value);
                rows.push({ percent, value, grade: gradeOf(percent) });
            });
        }
        const me = myValue();
        if (me != null) {
            const percent = percentOf(data, floor, me);
            const mine = { percent, value: me, grade: gradeOf(percent), mine: true };
            const same = rows.findIndex((row) => row.value === me);
            const below = rows.findIndex((row) => row.value < me);
            if (same >= 0) rows[same] = mine;
            else rows.splice(below < 0 ? rows.length : below, 0, mine);
        }
        const icon = `<img src="${icons[state.metric]}" alt="" class="ranked-dist-row__rank-icon">`;
        const badge = `<span class="brawler-dist-you">${ja ? 'あなた' : 'You'}</span>`;
        $('list').innerHTML = rows.map((row) => {
            const rating = `${chip(row.grade)}<span class="ranked-dist-row__percent-label"${ja ? '' : ' style="margin-right: 2px;"'}>${ja ? '上位' : 'Top'}</span><span class="ranked-dist-row__percent">${row.percent == null ? '-' : formatPercent(row.percent)}</span>`;
            const value = `${icon}<span class="ranked-dist-row__score">${format(row.value)}</span>`;
            const [left, right] = state.mode === 'percent' ? [rating, value] : [value, rating];
            return `<div class="ranked-dist-row ${ROW_CLASS[state.metric]}${row.mine ? ' ranked-dist-row--mine' : ''}">`
                + `<div class="ranked-dist-row__left">${left}${row.mine ? badge : ''}</div>`
                + `<div class="ranked-dist-row__right${state.mode === 'percent' ? '' : ' ranked-dist-row__right--rank'}">${right}</div></div>`;
        }).join('') + (state.mode === 'percent'
            ? `<button type="button" class="ranked-dist-toggle" data-bd-more><span>${state.expanded ? (ja ? '表示を減らす' : 'Show Less') : (ja ? '表示を増やす' : 'Show More')}</span><span class="ranked-dist-toggle__icon">${state.expanded ? '△' : '▽'}</span></button>`
            : '');
    }

    function drawRated(detail, animate) {
        const data = detail.metrics[state.metric];
        const streak = state.metric === 'max_win_streak';
        if (state.value == null) {
            const me = myValue();
            state.value = me ? me : (streak ? 10 : 1000);
        }
        const base = streak ? (ja ? '連勝数ベース' : 'By Streak') : (ja ? 'トロフィーベース' : 'By Trophies');
        const modeButton = (mode, label) => `<button type="button" class="gseg__item${state.mode === mode ? ' is-active' : ''}" data-bd-mode="${mode}" aria-pressed="${state.mode === mode}">${label}</button>`;
        el.body.innerHTML = `
            <div class="brawler-dist-panel">
                <div class="dist-graph" data-bd="graph"></div>
                <div class="brawler-dist-find">
                    <label class="brawler-dist-find__input"><img src="${icons[state.metric]}" alt=""><input type="number" inputmode="numeric" min="0" max="99999" data-bd="value" value="${state.value}" aria-label="${ja ? '調べる値' : 'Value to check'}"></label>
                    <span class="brawler-dist-find__result" data-bd="result" aria-live="polite"></span>
                </div>
            </div>
            <div class="gseg-row"><div class="gseg" role="group" aria-label="${ja ? '表示モード' : 'View mode'}">${modeButton('percent', ja ? '上位%ベース' : 'By Top %')}${modeButton('value', base)}</div></div>
            <div class="ranked-dist-list" data-bd="list"></div>`;
        drawGraph(data, detail.floor, animate);
        result(data, detail.floor);
        drawList(data, detail.floor);
        $('value').addEventListener('input', (event) => {
            state.value = Math.max(0, Math.min(99999, parseInt(event.target.value, 10) || 0));
            state.touched = true;
            moveCursor(state.value);
            result(data, detail.floor);
        });
    }

    // パワー・トップランカー。等級は付けず、割合だけを出す
    function drawShares(detail) {
        const power = state.metric === 'power';
        const shares = detail[state.metric]; // パワーは 1 から、トップランカーは 0 から
        const first = power ? 1 : 0;
        const last = first + shares.length - 1;
        const atLeast = (level) => shares.slice(level - first).reduce((sum, n) => sum + n, 0);
        const share = (n) => (n > 0 && n < .05 ? (ja ? '0.1%未満' : '<0.1%') : `${n.toFixed(1)}%`);
        const orMore = (level) => (ja ? `${level}以上` : `${level}+`);
        const powerLabel = ja ? 'パワー' : 'Power ';
        const tiles = power
            ? [[`${powerLabel}${last}`, last], [`${powerLabel}${orMore(9)}`, 9], [`${powerLabel}${orMore(7)}`, 7]]
            : [1, 2, 3].map((level) => [orMore(level), level]);
        const me = myValue();
        const max = Math.max(...shares) || 1;
        const rows = shares.map((n, i) => {
            const level = i + first;
            const label = power ? `${powerLabel}${level}` : level === 0 ? (ja ? '未到達' : 'None') : level === last ? orMore(level) : level;
            return { n, level, label, mine: me != null && Math.min(me, last) === level };
        }).reverse();
        el.body.innerHTML = `<div class="brawler-dist-tiles">${tiles.map(([label, level]) => `<div class="brawler-dist-tile"><span>${label}</span><b>${share(atLeast(level))}</b></div>`).join('')}</div>
            <div class="brawler-dist-bars${power ? '' : ' brawler-dist-bars--prestige'}">${rows.map((row) => `<div class="brawler-dist-bar${row.mine ? ' is-mine' : ''}"><span class="brawler-dist-bar__label">${power ? '' : `<img src="${rankIcons[row.level]}" alt="">`}${row.label}</span><span class="brawler-dist-bar__track"><i data-level="${row.level}" style="width:${Math.max(.6, row.n / max * 100)}%"></i></span><b>${share(row.n)}</b></div>`).join('')}</div>`;
    }

    function draw(animate = false) {
        const detail = details.get(state.id);
        el.portrait.src = config.portraitUrl.replace(config.placeholderId, state.id);
        el.metrics.querySelectorAll('[data-metric]').forEach((button) => {
            const active = button.dataset.metric === state.metric;
            button.classList.toggle('is-active', active);
            button.setAttribute('aria-pressed', String(active));
        });
        el.ranking.href = `${config.rankingUrl}?type=${state.metric === 'highest_trophies' ? 'alltime' : 'current'}&brawler_id=${state.id}`;
        el.guide.href = `${config.guideUrl.replace(config.placeholderId, state.id)}?tab=home`;
        const pending = !detail || detail.floor == null;
        drawMineRow(pending);
        if (detail) {
            const [, month, day] = detail.date.split('-').map(Number);
            const enDate = new Date(Date.UTC(2000, month - 1, day)).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
            el.meta.innerHTML = ja ? `所持者 <b>${format(detail.owners)}人</b>・${month}/${day}集計` : `<b>${format(detail.owners)}</b> owners · Updated ${enDate}`;
        } else {
            el.meta.textContent = '';
        }
        if (pending) {
            const text = !detail
                ? (ja ? '分布データを読み込めませんでした。しばらくしてから再度お試しください。' : 'Could not load distribution data. Please try again later.')
                : (ja ? 'データを集計中です。集計済みの所持者が1,000人を超えると分布が表示されます。' : 'Collecting data. The distribution will appear once more than 1,000 owners have been counted.');
            el.body.innerHTML = `<p class="ranked-dist-page__empty">${text}</p>`;
        } else if (RATED.includes(state.metric)) {
            drawRated(detail, animate);
        } else {
            drawShares(detail);
        }
        if (window.biGlassTabs) window.biGlassTabs.refresh();
    }

    function syncUrl() {
        const url = new URL(window.location.href);
        url.searchParams.set('brawler_id', state.id);
        url.searchParams.set('metric', state.metric);
        history.replaceState(history.state, '', url);
    }

    // ---------- 操作 ----------
    let requestId = 0;
    async function selectBrawler(id) {
        const request = ++requestId;
        if (!details.has(id)) {
            el.body.classList.add('is-loading');
            try {
                const res = await fetch(`${config.dataUrl}?brawler_id=${id}`, { credentials: 'same-origin' });
                const data = await res.json();
                if (!res.ok || !data.ok) throw new Error(`HTTP ${res.status}`);
                details.set(id, data.detail);
            } catch (e) {
                if (request !== requestId) return;
                el.body.classList.remove('is-loading');
                el.select.value = state.id;
                window.biNotice(ja ? '分布データを読み込めませんでした\n時間をおいて再度お試しください' : "Couldn't load the distribution\nPlease try again later", 'ng');
                return;
            }
            if (request !== requestId) return;
            el.body.classList.remove('is-loading');
        }
        state.id = id;
        // 同じ値をほかのキャラと比べられるよう、本人が選んだ値は残す
        if (!state.touched) state.value = null;
        draw(true);
        syncUrl();
    }

    el.select.addEventListener('change', () => selectBrawler(Number(el.select.value)));
    root.querySelectorAll('[data-bd-step]').forEach((button) => button.addEventListener('click', () => {
        const count = el.select.options.length;
        el.select.selectedIndex = (el.select.selectedIndex + Number(button.dataset.bdStep) + count) % count;
        selectBrawler(Number(el.select.value));
    }));
    el.metrics.addEventListener('click', (event) => {
        const button = event.target.closest('[data-metric]');
        if (!button || button.dataset.metric === state.metric) return;
        state.metric = button.dataset.metric;
        state.value = null;
        state.touched = false;
        state.expanded = false;
        draw(true);
        syncUrl();
    });
    el.body.addEventListener('click', (event) => {
        const detail = details.get(state.id);
        const mode = event.target.closest('[data-bd-mode]');
        if (mode) {
            state.mode = mode.dataset.bdMode;
            el.body.querySelectorAll('[data-bd-mode]').forEach((button) => {
                button.classList.toggle('is-active', button === mode);
                button.setAttribute('aria-pressed', String(button === mode));
            });
            drawList(detail.metrics[state.metric], detail.floor);
        } else if (event.target.closest('[data-bd-more]')) {
            state.expanded = !state.expanded;
            drawList(detail.metrics[state.metric], detail.floor);
        }
    });
    mineSwitch.addEventListener('click', (event) => {
        if (config.hasMainAccount) return;
        event.preventDefault();
        if (window.BINeedLogin && !config.hasUser) window.BINeedLogin.open('stats');
        else window.biNotice(ja ? 'メインアカウントが登録されていません' : 'No main account is registered', 'ng');
    });
    mineSwitch.addEventListener('change', () => { if (config.hasMainAccount) draw(); });
    root.querySelectorAll('.ranked-dist-mine-check__refresh').forEach((button) => button.addEventListener('click', (event) => {
        event.preventDefault();
        if (!state.refreshing) loadMine(true);
    }));
    const accountSelect = root.querySelector('.ranked-dist-mine-check__select');
    if (accountSelect) {
        accountSelect.value = state.account;
        accountSelect.addEventListener('change', () => {
            state.account = accountSelect.value;
            window.BIPlayerAccount.save(state.account);
            state.touched = false;
            loadMine(false);
        });
    }

    let width = root.clientWidth;
    new ResizeObserver(() => {
        if (root.clientWidth === width) return;
        width = root.clientWidth;
        const detail = details.get(state.id);
        if (detail && detail.floor != null && RATED.includes(state.metric)) drawGraph(detail.metrics[state.metric], detail.floor, false);
    }).observe(root);

    el.select.value = state.id; // 戻るボタンで開き直したときに、ブラウザが前の選択を残すことがある
    draw(true);
    loadMine(false);
})();
