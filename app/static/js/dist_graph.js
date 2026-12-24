/* /app/static/js/dist_graph.js */
// 分布のグラフ（SVG の棒グラフ）。押す・なぞると値を選べる。見た目は css/pages/brawler_distribution.css の .dist-graph。
// biDistGraph(box, options) で描き、選んだ値を外から動かす関数を返す。
//   bins: 棒の高さ（0〜1000）、step: 棒1本の幅（値）、end: 右端の値、tick: 目盛りの間隔
//   color(value): その値の棒の色、mine: 自分の値（なければ null）、value: 選択中の値、round: なぞったときの刻み
//   labels: { mine, graph }、animate: 棒を下から伸ばすか、onPick(value): 選ばれたとき
(function () {
    'use strict';

    const HEIGHT = 150;
    const TOP = 16;
    const BOTTOM = 18;
    const SIDE = 2;
    // 自分の値の近くを押したとみなす範囲と、押したまま動かしたとみなす距離 (px)
    const NEAR = 14;
    const DRAG = 6;

    window.biDistGraph = function biDistGraph(box, options) {
        const { bins, step, end, tick, color, mine, round, labels, onPick } = options;
        const width = Math.max(240, Math.round(box.clientWidth));
        const inner = width - SIDE * 2;
        const base = HEIGHT - BOTTOM;
        const x = (value) => SIDE + inner * Math.min(value, end) / end;
        const barWidth = inner / bins.length;
        const ticks = [];
        for (let value = tick; value < end; value += tick) ticks.push(value);
        const hasMine = mine != null && mine > 0;

        const bars = bins.map((height, i) => {
            const h = height / 1000 * (base - TOP);
            return `<rect data-value="${i * step}" x="${(SIDE + i * barWidth + Math.min(.6, barWidth * .1)).toFixed(2)}" y="${(base - h).toFixed(2)}"`
                + ` width="${Math.max(.8, barWidth - Math.min(1.2, barWidth * .2)).toFixed(2)}" height="${h.toFixed(2)}" rx="${Math.min(2, barWidth / 4).toFixed(1)}" fill="${color(Math.max(1, i * step))}"/>`;
        }).join('');
        const mineX = hasMine ? x(mine) : 0;
        box.innerHTML = `<svg viewBox="0 0 ${width} ${HEIGHT}" role="img" aria-label="${labels.graph}">`
            + ticks.map((value) => `<line class="dist-graph__grid" x1="${x(value)}" x2="${x(value)}" y1="${TOP}" y2="${base}"/><text class="dist-graph__tick" x="${x(value)}" y="${HEIGHT - 5}" text-anchor="middle">${value.toLocaleString('en-US')}</text>`).join('')
            + `<g class="dist-graph__bars${options.animate ? ' is-in' : ''}">${bars}</g>`
            + `<line class="dist-graph__base" x1="0" x2="${width}" y1="${base}" y2="${base}"/>`
            + (hasMine ? `<g class="dist-graph__mine"><line x1="${mineX}" x2="${mineX}" y1="${TOP - 2}" y2="${base}"/><text x="${Math.max(18, Math.min(width - 18, mineX))}" y="10" text-anchor="middle">${labels.mine}</text></g>` : '')
            + `<g class="dist-graph__cursor"><line y1="${TOP - 2}" y2="${base}"/><circle cy="${base}" r="5"/></g></svg>`;

        const svg = box.firstElementChild;
        const cursor = svg.querySelector('.dist-graph__cursor');
        const rects = [...svg.querySelectorAll('rect')];
        let current = 0;

        function move(value) {
            current = value;
            cursor.setAttribute('transform', `translate(${x(value)},0)`);
            rects.forEach((rect) => rect.classList.toggle('is-under', Number(rect.dataset.value) + step <= value));
        }
        function position(event) {
            const rect = svg.getBoundingClientRect();
            return (event.clientX - rect.left) / rect.width * width;
        }
        function valueAt(px) {
            const value = Math.round((px - SIDE) / inner * end / round) * round;
            return Math.max(0, Math.min(end, value));
        }
        function pick(value) {
            move(value);
            onPick(value);
        }

        // 自分の値から離れた所を選んでいるときに自分の値の近くを押したら、自分の値にそろえる。
        // すでに近くを選んでいるときは、細かく選び直せるようそろえない。押したまま動かしたら、そのまま付いてくる
        let downX = null;
        let snapped = false;
        svg.addEventListener('pointerdown', (event) => {
            if (event.button) return;
            downX = position(event);
            snapped = hasMine && Math.abs(downX - mineX) <= NEAR && Math.abs(x(current) - mineX) > NEAR;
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

        move(options.value);
        return move;
    };
})();
