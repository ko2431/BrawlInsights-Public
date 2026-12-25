/* /app/static/js/pages/brawler_rating.js */
// プロフィール下部のキャラクター一覧の評価（同じキャラの所持者の中での上位%）。
// 3指標の評価はサーバーがカードに入れてあり、どれを出すかは .brawler-section の data-rate を見て CSS が決める。
// ここでは、指標の切り替え、等級の内訳のバー、評価順のときの並べ替えだけを受け持つ。
// フラグメントを差し込んだ直後に window.biBrawlerRating.init() を呼ぶ。
(function () {
    'use strict';

    const DEFAULT_METRIC = 'highest_trophies';
    const FAMILIES = ['SS', 'S', 'A', 'B', 'C', 'D'];
    const GAP = 2; // バーの色の間 (px)
    const KEY_GAP = 12; // 内訳の文字の間 (px)
    const MIN_WIDTH = 4; // 体数が少ない色の最小の幅 (px)
    let observer = null;

    // カードの data-rate-keys（指標ごとの「評価順の並び,値,等級」）を読む
    function readCards(section, metrics) {
        return [...section.querySelectorAll('.brawler-card-accordion')].map((el) => {
            const ratings = {};
            if (el.dataset.rateKeys) {
                el.dataset.rateKeys.split(';').forEach((part, i) => {
                    const [order, value, grade] = part.split(',');
                    ratings[metrics[i]] = { order: Number(order), value: Number(value), grade };
                });
            }
            return { el, id: Number(el.dataset.brawler), ratings };
        });
    }

    function buildTally(section) {
        const bar = section.querySelector('.pb-tally__bar');
        const keys = section.querySelector('.pb-tally__keys');
        bar.innerHTML = FAMILIES.map((f) => `<i data-family="${f}"></i>`).join('');
        keys.innerHTML = FAMILIES.map((f) => `<span data-family="${f}"><i data-family="${f}"></i>${f}<b></b></span>`).join('');
    }

    function countFamilies(cards, metric) {
        const counts = Object.fromEntries(FAMILIES.map((f) => [f, 0]));
        cards.forEach(({ ratings }) => {
            const grade = ratings[metric] && ratings[metric].grade;
            if (grade && grade !== '-') counts[grade === 'SS' ? 'SS' : grade[0]]++;
        });
        return counts;
    }

    // 内訳の文字は、バーのその色の左端にそろえる。前の文字と近いときは右へずらし、右端からはみ出すときは左へ戻す
    function placeTally(section, counts) {
        const shown = FAMILIES.filter((f) => counts[f]);
        section.querySelector('.pb-tally').hidden = !shown.length;
        if (!shown.length) return;
        const bar = section.querySelector('.pb-tally__bar');
        const width = bar.clientWidth;
        if (!width) return;
        const total = shown.reduce((sum, f) => sum + counts[f], 0);
        const room = width - GAP * (shown.length - 1);
        const small = shown.filter((f) => room * counts[f] / total < MIN_WIDTH);
        const restRoom = room - MIN_WIDTH * small.length;
        const restTotal = total - small.reduce((sum, f) => sum + counts[f], 0);
        const placed = [];
        let x = 0;
        FAMILIES.forEach((f) => {
            const segment = bar.querySelector(`[data-family="${f}"]`);
            const key = section.querySelector(`.pb-tally__keys > [data-family="${f}"]`);
            const w = !counts[f] ? 0 : small.includes(f) ? MIN_WIDTH : restRoom * counts[f] / restTotal;
            segment.style.width = `${w}px`;
            segment.style.transform = `translateX(${x}px)`;
            key.querySelector('b').textContent = counts[f];
            key.classList.toggle('is-zero', !counts[f]);
            if (counts[f]) {
                placed.push({ key, x, w: key.offsetWidth });
                x += w + GAP;
            }
        });
        placed.forEach((item, i) => {
            if (i) item.x = Math.max(item.x, placed[i - 1].x + placed[i - 1].w + KEY_GAP);
        });
        for (let i = placed.length - 1, limit = width; i >= 0; i--) {
            placed[i].x = Math.max(0, Math.min(placed[i].x, limit - placed[i].w));
            limit = placed[i].x - KEY_GAP;
        }
        placed.forEach((item) => { item.key.style.transform = `translateX(${item.x}px)`; });
    }

    // 評価順のときだけ、選んだ指標で並べ直す（見出しの形は profile_fragment.html と同じ）
    function regroup(section, cards, metric) {
        const ja = section.dataset.lang === 'ja';
        const wrap = section.querySelector('.profile-groups');
        const sorted = [...cards].sort((a, b) => {
            const ra = a.ratings[metric];
            const rb = b.ratings[metric];
            return (ra ? ra.order : 10002) - (rb ? rb.order : 10002)
                || (rb ? rb.value : 0) - (ra ? ra.value : 0)
                || a.id - b.id;
        });
        const fragment = document.createDocumentFragment();
        let current = null;
        sorted.forEach((card) => {
            const rating = card.ratings[metric];
            const label = !rating ? (ja ? '集計中' : 'Pending') : rating.grade === '-' ? (ja ? '評価なし' : 'Unrated') : rating.grade;
            if (!current || current.label !== label) {
                const group = document.createElement('div');
                group.className = 'profile-group';
                const heading = document.createElement('h3');
                heading.className = 'profile-group__heading';
                const badge = document.createElement('span');
                badge.className = rating && rating.grade !== '-'
                    ? `pb-group-grade stats-table-rating-grade stats-table-rating-grade--${rating.grade}`
                    : 'profile-group__badge';
                badge.textContent = label;
                const count = document.createElement('small');
                const grid = document.createElement('div');
                grid.className = 'brawler-grid';
                heading.append(badge, count);
                group.append(heading, grid);
                fragment.append(group);
                current = { label, grid, count, n: 0 };
            }
            current.grid.append(card.el);
            current.n++;
            current.count.textContent = current.n + (ja ? '体' : '');
        });
        wrap.replaceChildren(fragment);
    }

    // 並び替えの送信と、開き直したときの URL に、選んだ指標を引き継ぐ（初期の最多トロフィーなら付けない）
    function carryMetric(section, metric) {
        const input = section.querySelector('[data-rate-input]');
        if (input) {
            input.value = metric;
            input.disabled = metric === DEFAULT_METRIC;
        }
        const url = new URL(window.location.href);
        if (metric === DEFAULT_METRIC) url.searchParams.delete('rate');
        else url.searchParams.set('rate', metric);
        history.replaceState(history.state, '', url);
    }

    function init() {
        const section = document.querySelector('.brawler-section--rated');
        if (!section || section.dataset.rateReady) return;
        section.dataset.rateReady = '1';
        const buttons = [...section.querySelectorAll('[data-rate-metric]')];
        const cards = readCards(section, buttons.map((b) => b.dataset.rateMetric));
        let metric = section.dataset.rate;
        let counts = countFamilies(cards, metric);
        buildTally(section);
        placeTally(section, counts);

        if (observer) observer.disconnect();
        // 読み込み中や折りたたみ中は幅が0なので、表示されたとき・幅が変わったときに置き直す
        observer = new ResizeObserver(() => placeTally(section, counts));
        observer.observe(section.querySelector('.pb-tally'));

        section.addEventListener('click', (event) => {
            const button = event.target.closest('[data-rate-metric]');
            if (!button || button.dataset.rateMetric === metric) return;
            metric = button.dataset.rateMetric;
            section.dataset.rate = metric;
            buttons.forEach((b) => {
                b.classList.toggle('is-active', b === button);
                b.setAttribute('aria-pressed', String(b === button));
            });
            section.querySelectorAll('[data-dist-link]').forEach((link) => {
                const url = new URL(link.href);
                url.searchParams.set('metric', metric);
                link.href = url.toString();
            });
            counts = countFamilies(cards, metric);
            placeTally(section, counts);
            if (section.dataset.sort === 'rating') regroup(section, cards, metric);
            carryMetric(section, metric);
        });
        if (window.biGlassTabs) window.biGlassTabs.refresh();
    }

    window.biBrawlerRating = { init };
})();
