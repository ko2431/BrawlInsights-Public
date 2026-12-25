/* /app/static/js/dist_graph.js */
// 分布ページ（ガチバトルランク分布・プレイヤー各種データ分布・キャラクター各種データ分布）のグラフ。見た目は css/components/dist_graph.css。
// SVG の棒グラフで、押す・なぞると値を選べる。描いたあと、選んだ値を外から動かす関数を返す。
//   biDistGraph(box, options)  値を横軸にしたグラフ。棒の色は値ごと
//   biRankGraph(box, options)  ランクの節目がある指標のグラフ。1ランクを同じ幅の1本にし、帯（ブロンズ・シルバー…）の色と境目を添える
//   biDistTools                等級の色・上位%の計算など、分布ページで共通の処理
(function () {
    'use strict';

    // 自分の値の近くを押したとみなす範囲と、押したまま動かしたとみなす距離 (px)
    const NEAR = 14;
    const DRAG = 6;

    const GRADE_COLORS = { SS: '#fd33d8', 'S+': '#fd3387', S: '#fd3333', 'S-': '#fd7033', 'A+': '#fdd533', A: '#fde933', 'A-': '#dffd33', 'B+': '#87fd33', B: '#33fd84', 'B-': '#33fdba', 'C+': '#33fdfd', C: '#33e2fd', 'C-': '#33cbfd', 'D+': '#33adfd', D: '#337dfd', 'D-': '#3351fd' };

    window.biDistTools = {
        GRADE_COLORS,
        chip: (grade) => `<span class="stats-table-rating-grade${grade === '-' ? '' : ` stats-table-rating-grade--${grade}`}">${grade}</span>`,
        formatPercent: (p) => (p < 1 ? p.toFixed(2) : p < 10 ? p.toFixed(1) : String(Math.round(p))) + '%',
        gradeOf: (grades, percent) => (percent == null ? '-' : grades.find(([, limit]) => percent <= limit)[0]),
        // 上位%ごとの目標値（大きい順）から、その値の上位%を求める。zero 以下の値には付けない
        percentOf(targets, percents, value, zero = 0) {
            if (value <= zero) return null;
            let left = 0;
            let right = targets.length - 1;
            let result = percents[right];
            while (left <= right) {
                const mid = (left + right) >> 1;
                if (value >= targets[mid]) {
                    result = percents[mid];
                    right = mid - 1;
                } else {
                    left = mid + 1;
                }
            }
            return result;
        },
        // 集計日（日本時間）。ja は 12/25、en は Dec 25
        date: (value, ja) => new Date(value).toLocaleDateString(ja ? 'ja-JP' : 'en-US', { month: ja ? 'numeric' : 'short', day: 'numeric', timeZone: 'Asia/Tokyo' }),
    };

    // 押す・なぞる操作。自分の値から離れた所を選んでいるときに自分の値の近くを押したら、自分の値にそろえる。
    // すでに近くを選んでいるときは、細かく選び直せるようそろえない。押したまま動かしたら、そのまま付いてくる
    function setupDrag(svg, width, { mine, mineX, x, valueAt, current, pick }) {
        let downX = null;
        let snapped = false;
        const position = (event) => {
            const rect = svg.getBoundingClientRect();
            return (event.clientX - rect.left) / rect.width * width;
        };
        svg.addEventListener('pointerdown', (event) => {
            if (event.button) return;
            downX = position(event);
            snapped = mineX != null && Math.abs(downX - mineX) <= NEAR && Math.abs(x(current()) - mineX) > NEAR;
            svg.setPointerCapture(event.pointerId);
            pick(snapped ? mine : valueAt(downX));
        });
        svg.addEventListener('pointermove', (event) => {
            if (downX == null) return;
            const px = position(event);
            if (snapped) {
                if (Math.abs(px - downX) < DRAG) return;
                snapped = false;
            }
            pick(valueAt(px));
        });
        ['pointerup', 'pointercancel'].forEach((type) => svg.addEventListener(type, () => { downX = null; }));
    }

    const mineMark = (mineX, width, top, base, label) => (mineX == null ? '' : `<g class="dist-graph__mine"><line x1="${mineX}" x2="${mineX}" y1="${top}" y2="${base}"/><text x="${Math.max(18, Math.min(width - 18, mineX))}" y="10" text-anchor="middle">${label}</text></g>`);
    const cursorMark = (top, base) => `<g class="dist-graph__cursor"><line y1="${top}" y2="${base}"/><circle cy="${base}" r="5"/></g>`;

    // ---------- 値を横軸にしたグラフ ----------
    //   bins: 棒の高さ（0〜1000）、start・end: 左端・右端の値（start の既定は 0）、step: 棒1本の幅（値）、ticks: 目盛りの値
    //   color(value): その値から始まる棒の色、mine: 自分の値（なければ null）、value: 選択中の値、round: なぞったときの刻み
    //   labels: { mine, graph }、animate: 棒を下から伸ばすか、onPick(value): 選ばれたとき
    window.biDistGraph = function biDistGraph(box, options) {
        const { bins, start = 0, step, end, ticks, color, round, labels, onPick } = options;
        const HEIGHT = 150;
        const TOP = 16;
        const BASE = 132;
        const SIDE = 2;
        const width = Math.max(240, Math.round(box.clientWidth));
        const inner = width - SIDE * 2;
        const x = (value) => SIDE + inner * Math.max(0, Math.min(1, (value - start) / (end - start)));
        const barWidth = inner / bins.length;
        const mine = options.mine != null && options.mine > start ? options.mine : null;
        const mineX = mine == null ? null : x(mine);

        const bars = bins.map((height, i) => {
            const h = height / 1000 * (BASE - TOP);
            const from = start + i * step;
            return `<rect data-end="${from + step}" x="${(SIDE + i * barWidth + Math.min(.6, barWidth * .1)).toFixed(2)}" y="${(BASE - h).toFixed(2)}"`
                + ` width="${Math.max(.8, barWidth - Math.min(1.2, barWidth * .2)).toFixed(2)}" height="${h.toFixed(2)}" rx="${Math.min(2, barWidth / 4).toFixed(1)}" fill="${color(from)}"/>`;
        }).join('');
        box.innerHTML = `<svg viewBox="0 0 ${width} ${HEIGHT}" role="img" aria-label="${labels.graph}">`
            + ticks.map((value) => `<line class="dist-graph__grid" x1="${x(value)}" x2="${x(value)}" y1="${TOP}" y2="${BASE}"/><text class="dist-graph__tick" x="${x(value)}" y="${HEIGHT - 5}" text-anchor="middle">${value.toLocaleString('en-US')}</text>`).join('')
            + `<g class="dist-graph__bars${options.animate ? ' is-in' : ''}">${bars}</g>`
            + `<line class="dist-graph__base" x1="0" x2="${width}" y1="${BASE}" y2="${BASE}"/>`
            + mineMark(mineX, width, TOP - 2, BASE, labels.mine)
            + cursorMark(TOP - 2, BASE) + '</svg>';

        const svg = box.firstElementChild;
        const cursor = svg.querySelector('.dist-graph__cursor');
        const rects = [...svg.querySelectorAll('rect')];
        let current = options.value;

        function move(value) {
            current = value;
            cursor.setAttribute('transform', `translate(${x(value)},0)`);
            rects.forEach((rect) => rect.classList.toggle('is-under', Number(rect.dataset.end) <= value + 1e-9));
        }
        function valueAt(px) {
            const value = Math.round((start + (end - start) * (px - SIDE) / inner) / round) * round;
            return Number(Math.max(start, Math.min(options.max == null ? end : options.max, value)).toFixed(2));
        }
        function pick(value) {
            move(value);
            onPick(value);
        }
        setupDrag(svg, width, { mine, mineX, x, valueAt, current: () => current, pick });
        move(current);
        return move;
    };

    // ---------- ランクの節目がある指標のグラフ ----------
    //   cuts: 各ランクの下限（小さい順）、shares: 「ランクなし」と各ランクの割合（%）、discrete: 値そのものがランクか（旧パワーリーグなど）
    //   theme: 色の組、icon(rank): アイコンの URL（rank 0 は「ランクなし」。なければ空）、mine・value・labels・animate・onPick は上と同じ（labels.none は「なし」、labels.short(value) は桁の多い数字の縮め方）
    const LEAGUES = ['#c8824a', '#9aa9bd', '#e3b01f', '#3fb6ea', '#a45cf0', '#e5484d'];
    const byThree = (rank) => Math.floor((rank - 1) / 3);
    const THEMES = {
        ranked: { group: byThree, colors: [...LEAGUES, '#4cb81c', 'var(--dist-pro)'] },
        old_pl: { group: byThree, colors: [...LEAGUES, '#efca20'] },
        record: { group: (rank) => rank - 1, colors: ['#b9824c', '#9aa9bd', '#e3b01f', '#46bcd2', '#cf4fa8', '#e5484d', '#efca20', '#5abe5a', 'var(--dist-record-9)', 'var(--dist-record-10)', 'var(--dist-record-11)', 'url(#dist-rainbow)'] },
        fame: { group: byThree, colors: ['#28aa96', '#aeb0b8', '#e5484d', '#f08c28', '#efca20', 'var(--dist-meteor)', '#5abe5a', '#a45cf0'] },
    };
    const RAINBOW = ['#ff9aa5', '#ffc48a', '#f2e35a', '#83e6a0', '#83c2ff', '#cf95ff'];

    // 境目の数字の並べ方を決める。そのままの数字が1段に並ばなければ short（12.3万 など）、それでも並ばなければ上下2段にする
    function layoutCuts(box, positions, values, width, short) {
        // 文字幅は、実際と同じ見た目の文字を一度描いて測る
        box.innerHTML = '<svg><text class="dist-graph__tick"></text></svg>';
        const sample = box.querySelector('text');
        const widthOf = (text) => { sample.textContent = text; return sample.getComputedTextLength(); };
        const place = (texts, rows) => {
            const edges = Array(rows).fill(-Infinity);
            let fits = true;
            const labels = texts.map((text, i) => {
                const half = widthOf(text) / 2;
                const x = Math.min(positions[i], width - half - 2);
                if (x - half < edges[i % rows] + 5) fits = false;
                edges[i % rows] = x + half;
                return { text, x, row: i % rows };
            });
            return { labels, rows, fits };
        };
        const full = values.map((value) => value.toLocaleString('en-US'));
        const shortened = values.map((value, i) => (value >= 10000 ? short(value) : full[i]));
        let result = null;
        for (const [texts, rows] of [[full, 1], [shortened, 1], [full, 2], [shortened, 2]]) {
            result = place(texts, rows);
            if (result.fits) break;
        }
        return result;
    }

    window.biRankGraph = function biRankGraph(box, options) {
        const { cuts, shares, discrete, icon, labels, onPick } = options;
        const { group, colors } = THEMES[options.theme];
        const TOP = 31;
        const BASE = 164;
        const count = cuts.length;
        const width = Math.max(240, Math.round(box.clientWidth));
        const column = width / (count + 1);
        // 最上位は上限がないので、1つ下のランクと同じ幅とみなす
        const upper = (rank) => (rank < count ? cuts[rank] : cuts[count - 1] * 2 - cuts[count - 2]);
        const rankOf = (value) => { let rank = 0; while (rank < count && value >= cuts[rank]) rank++; return rank; };
        function x(value) {
            const rank = rankOf(value);
            if (rank === 0 || discrete) return column * (rank + .5);
            const lower = cuts[rank - 1];
            return column * (rank + Math.min(1, (value - lower) / (upper(rank) - lower)));
        }
        function valueAt(px) {
            const rank = Math.max(0, Math.min(count, Math.floor(px / column)));
            if (rank === 0) return 0;
            if (discrete) return cuts[rank - 1];
            const lower = cuts[rank - 1];
            const size = upper(rank) - lower;
            const round = 10 ** Math.max(0, Math.floor(Math.log10(size / 20)));
            const value = Math.round((lower + size * Math.max(0, Math.min(1, px / column - rank))) / round) * round;
            return Math.max(lower, Math.min(lower + size - 1, value));
        }

        const mine = options.mine != null && options.mine > 0 ? options.mine : null;
        const mineX = mine == null ? null : x(mine);
        const peak = Math.sqrt(Math.max(...shares)) || 1;
        const heights = shares.map((share) => Math.sqrt(share) / peak * (BASE - TOP));
        const color = (rank) => (rank === 0 ? 'var(--dist-none)' : colors[group(rank)]);
        const groups = [];
        for (let rank = 1; rank <= count; rank++) {
            const last = groups[groups.length - 1];
            if (last && group(last.from) === group(rank)) last.to = rank;
            else groups.push({ from: rank, to: rank });
        }
        const gap = Math.min(1.5, column * .08);
        const iconSize = Math.min(19, column * (groups.length === count ? 1 : 3) - 3);
        const iconImage = (rank, center) => `<image href="${icon(rank)}" x="${(center - iconSize / 2).toFixed(2)}" y="${BASE + 3 + (19 - iconSize) / 2}" width="${iconSize}" height="${iconSize}"/>`;
        const marks = discrete ? { labels: [], rows: 0 } : layoutCuts(box, groups.map(({ from }) => column * from), groups.map(({ from }) => cuts[from - 1]), width, labels.short);
        const HEIGHT = 186 + (marks.rows ? 3 + marks.rows * 11 : 0);

        box.innerHTML = `<svg viewBox="0 0 ${width} ${HEIGHT}" role="img" aria-label="${labels.graph}">`
            + `<defs><linearGradient id="dist-rainbow">${RAINBOW.map((c, i) => `<stop offset="${i * 20}%" stop-color="${c}"/>`).join('')}</linearGradient></defs>`
            + groups.map(({ from, to }) => `<rect class="dist-graph__band" x="${(column * from).toFixed(2)}" y="${TOP - 5}" width="${(column * (to - from + 1)).toFixed(2)}" height="${BASE - TOP + 5}" fill="${color(from)}"/>`
                + `<line class="dist-graph__edge" x1="${(column * from).toFixed(2)}" x2="${(column * from).toFixed(2)}" y1="${TOP - 5}" y2="${BASE + 4}"/>`).join('')
            + `<g class="dist-graph__bars${options.animate ? ' is-in' : ''}">` + heights.map((h, rank) => `<rect x="${(column * rank + gap).toFixed(2)}" y="${(BASE - h).toFixed(2)}" width="${(column - gap * 2).toFixed(2)}" height="${h.toFixed(2)}" rx="${Math.min(2.5, column / 5).toFixed(1)}" fill="${color(rank)}"/>`).join('') + '</g>'
            + `<line class="dist-graph__base" x1="0" x2="${width}" y1="${BASE}" y2="${BASE}"/>`
            + (icon(0) ? iconImage(0, column / 2) : `<text class="dist-graph__tick" x="${column / 2}" y="${BASE + 16}" text-anchor="middle">${labels.none}</text>`)
            + groups.map(({ from, to }) => iconImage(from, column * (from + to + 1) / 2)).join('')
            + marks.labels.map(({ text, x: center, row }) => `<text class="dist-graph__tick" x="${center.toFixed(2)}" y="${197 + row * 11}" text-anchor="middle">${text}</text>`).join('')
            + mineMark(mineX, width, 13, BASE, labels.mine)
            + cursorMark(TOP - 5, BASE)
            + '<g class="dist-graph__share"><rect y="-13" height="17" rx="5"/><text text-anchor="middle"></text></g></svg>';

        const svg = box.firstElementChild;
        const cursor = svg.querySelector('.dist-graph__cursor');
        const share = svg.querySelector('.dist-graph__share');
        const rects = [...svg.querySelectorAll('.dist-graph__bars rect')];
        let current = options.value;

        function move(value) {
            current = value;
            const rank = rankOf(value);
            cursor.setAttribute('transform', `translate(${x(value)},0)`);
            rects.forEach((rect, i) => rect.classList.toggle('is-picked', i === rank));
            // 選んだランクの割合を、棒のすぐ上に出す
            const [plate, text] = share.children;
            const n = shares[rank];
            text.textContent = n > 0 && n < .01 ? '<0.01%' : `${n.toFixed(n < 1 ? 2 : 1)}%`;
            const w = text.getComputedTextLength() + 8;
            plate.setAttribute('width', w);
            plate.setAttribute('x', -w / 2);
            share.setAttribute('transform', `translate(${Math.max(w / 2, Math.min(width - w / 2, column * (rank + .5)))},${BASE - heights[rank] - 5})`);
        }
        function pick(value) {
            move(value);
            onPick(value);
        }
        setupDrag(svg, width, { mine, mineX, x, valueAt, current: () => current, pick });
        move(current);
        return move;
    };
})();
