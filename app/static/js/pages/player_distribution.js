/* /app/static/js/pages/player_distribution.js */
// ガチバトルランク分布・プレイヤー各種データ分布のグラフと値の入力欄。
// 各ページのフラグメント（Alpine）が、指標や自分の値が変わるたびに biPlayerDistPanel(el, options) を呼ぶ。
//   key: 指標、graph: サーバーが作ったグラフのデータ（services/distribution_graph.py）、percents・grades: 上位%と等級の区切り
//   mine: 自分の値 { value, percent }（出さないときは null）、icon: 入力欄のアイコン、ja: 日本語か
//   theme・rankName(rank)・rankIcon(rank): ランクの節目がある指標の色・名前・アイコン
(function () {
    'use strict';

    const { GRADE_COLORS, chip, formatPercent, gradeOf, percentOf } = window.biDistTools;
    const DECIMALS = { average_power: 2, average_highest_trophies: 2, average_current_trophies: 2 };
    const format = (n, digits = 0) => Number(n).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });

    // 目盛りの間隔を、きりのいい値にそろえる
    function niceStep(raw) {
        const base = 10 ** Math.floor(Math.log10(raw));
        return [1, 2, 2.5, 5, 10].map((n) => n * base).find((n) => n >= raw * .999);
    }

    function ticksOf(graph, width) {
        const step = Math.max(graph.step >= 1 ? 1 : graph.step, niceStep((graph.end - graph.start) / (width > 700 ? 9 : 5)));
        const ticks = [];
        for (let value = graph.start + step; value < graph.end - step * .25; value += step) ticks.push(value);
        return ticks;
    }

    function draw(el) {
        const state = el.__dist;
        const { options } = state;
        const { key, graph, percents, grades, ja } = options;
        if (!graph || !el.clientWidth) return;
        state.width = el.clientWidth;
        const changed = state.key !== key;
        if (changed) Object.assign(state, { key, touched: false });

        const rank = graph.type === 'rank';
        const zero = rank ? 0 : graph.start;
        const mine = options.mine ? options.mine.value : null;
        // 何も選んでいないときは自分の値、なければ真ん中の人の値を選んでおく
        if (!state.touched) state.value = mine != null ? mine : graph.targets[percents.indexOf(50)];

        const decimals = DECIMALS[key] || 0;
        const shown = (value) => String(Number(Number(value).toFixed(decimals)));
        const labels = { mine: ja ? 'あなた' : 'You', none: ja ? 'なし' : 'None', short: (n) => (ja ? `${(n / 10000).toFixed(1)}万` : `${n / 1000}k`), graph: rank ? (ja ? 'ランクごとの分布のグラフ' : 'Distribution by rank') : (ja ? '分布のグラフ' : 'Distribution graph') };
        el.innerHTML = `<div class="dist-graph${rank ? ' dist-graph--rank' : ''}"></div><div class="dist-find">`
            + (graph.discrete ? '' : `<label class="dist-find__input dist-find__input--wide"><img src="${options.icon}" alt=""><input type="number" inputmode="decimal" min="0" step="any" value="${shown(state.value)}" aria-label="${ja ? '調べる値' : 'Value to check'}"></label>`)
            + '<span class="dist-find__result" aria-live="polite"></span></div>';
        const [box, find] = el.children;
        const input = find.querySelector('input');
        const output = find.lastElementChild;
        const unit = (n) => (key === 'estimated_play_time' ? (ja ? '時間' : 'h') : graph.discrete ? (ja ? 'ランク' : n === 1 ? ' rank' : ' ranks') : '');

        const percentAt = (value) => (options.mine && value === mine ? options.mine.percent : percentOf(graph.targets, percents, value, zero));
        function nextGrade(value, percent) {
            const current = percent == null ? grades.length : grades.findIndex(([, limit]) => percent <= limit);
            for (let i = current - 1; i >= 0; i--) {
                const target = graph.targets[percents.indexOf(grades[i][1])];
                if (target > value) return { grade: gradeOf(grades, percentOf(graph.targets, percents, target, zero)), diff: target - value };
            }
            return null;
        }
        function formatDiff(diff) {
            // 手入力で小数第3位以降まで指定されても、正の差を「あと0.00」と表示しない
            if (decimals && diff < 0.01 - 1e-9) return ja ? '0.01未満' : '&lt;0.01';
            return format(diff, decimals);
        }
        function result(value) {
            const percent = percentAt(value);
            const next = nextGrade(value, percent);
            const top = `<span class="dist-find__top">${chip(gradeOf(grades, percent))}<b>${percent == null ? '-' : `<small>${ja ? '上位' : 'Top '}</small>${formatPercent(percent)}`}</b></span>`;
            const diff = next && `<b>${formatDiff(next.diff)}</b>${unit(next.diff)}`;
            const sub = `<span class="dist-find__sub">${next ? (ja ? `${next.grade}まであと${diff}` : `${diff} to ${next.grade}`) : (ja ? '最高評価' : 'Highest rating')}</span>`;
            if (!rank) {
                output.innerHTML = top + sub;
                return;
            }
            const at = graph.cuts.filter((cut) => value >= cut).length;
            const icon = options.rankIcon(at);
            output.innerHTML = `<span class="dist-find__rank">${icon ? `<img src="${icon}" alt="">` : ''}<b>${options.rankName(at)}</b>${percent == null ? '' : top}</span>${sub}`;
        }

        const common = {
            mine,
            value: state.value,
            labels,
            animate: changed,
            onPick(value) {
                state.value = value;
                state.touched = true;
                if (input) input.value = shown(value);
                result(value);
            },
        };
        const move = rank
            ? window.biRankGraph(box, { ...common, cuts: graph.cuts, shares: graph.shares, discrete: graph.discrete, theme: options.theme, icon: options.rankIcon })
            : window.biDistGraph(box, {
                ...common,
                bins: graph.bins,
                start: graph.start,
                step: graph.step,
                end: graph.end,
                max: graph.end - (graph.step < 1 ? graph.step : 0),
                ticks: ticksOf(graph, el.clientWidth),
                round: graph.step < 1 ? graph.step : Math.max(1, 10 ** Math.floor(Math.log10(Math.max(1, graph.step / 5)))),
                // 左端の棒が「0の人」だけのときは、評価が付かないので灰色にする
                color: (value) => (graph.zero_bar && value === 0 ? 'var(--dist-none)' : GRADE_COLORS[gradeOf(grades, percentOf(graph.targets, percents, Math.max(value, graph.start + Math.min(1, graph.step)), zero))]),
            });
        result(state.value);
        if (input) {
            input.addEventListener('input', () => {
                state.value = Math.max(zero, Math.min(99999999, parseFloat(input.value) || 0));
                state.touched = true;
                move(state.value);
                result(state.value);
            });
        }
    }

    window.biPlayerDistPanel = function biPlayerDistPanel(el, options) {
        if (!el.__dist) {
            el.__dist = { width: 0, key: null, value: null, touched: false };
            // 読み込み中は隠れているので、表示されて幅が決まったときと、幅が変わったときに描く
            new ResizeObserver(() => { if (el.clientWidth !== el.__dist.width) draw(el); }).observe(el);
        }
        el.__dist.options = options;
        draw(el);
    };

    // 一番下の「対象プレイヤー ○人・12/25集計」
    window.biPlayerDistMeta = function biPlayerDistMeta(data, ja) {
        if (!data || !data.available || !data.population || !data.updated_at) return '';
        const people = format(data.population);
        const date = window.biDistTools.date(data.updated_at, ja);
        return ja ? `対象プレイヤー <b>${people}人</b>・${date}集計` : `<b>${people}</b> players · Updated ${date}`;
    };
})();
