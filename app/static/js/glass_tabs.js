// /app/static/js/glass_tabs.js
// リキッドグラスのサブタブ（css/components/glass_tabs.css）の動き。統計データ・ツール・アカウントタブで共通。
// - 選ばれたタブ（.gtab.is-active）に白い札を動かす。どのタブを選ぶかは各画面（Alpine）が is-active で決め、
//   ここではクラスの変化を見て札を追わせるだけ（各画面の状態の持ち方には手を入れない）
// - 上に貼り付いたか（直前の .gtabs-anchor が貼り付く位置より上に出たか）を見て、.gtabs と .gtabs-edge に印を付ける
// - ぼかす範囲（.gtabs-edge の高さ）を、貼り付いたサブタブの下端より少し下までにする
// 画面からは window.biGlassTabs.scrollToTop(nav)（そのサブタブの先頭へ戻す）・stickyBottom(nav)（貼り付いたサブタブの下端）を使う
// タブが別のページへのリンクのとき（nav に data-glass-tabs-links）は、押した時点で札を先に動かしてから移動する。
// 戻るボタンでそのページが復元された（bfcache）ときは、元の選択に戻す
// タブより後ろの兄弟の data-glass-follow（絞り込みのバー .gfilters・アイコンの並び .gslots など）は、タブのすぐ下に続けて貼り付け、
// 貼り付いている間はぼかす範囲もその下までにする。間に別の中身があってもよい（その中身はタブの裏へ流れる）。
// 貼り付いたかは、続くものの直前に足す印（.gtabs-anchor--follow）で見る。タブが幅で貼り付かない（--pc-only）ときは、続くものだけが上に貼り付く
// 絞り込みのバーの各ボタンは、重ねたラベルの幅だけ値を右にずらす（fitFilters）
// セグメント（.gseg）・アイコンの並び（.gslots__list）にも白い札を足し、選んだボタン（.is-active）へ滑らせる。
// ボタンが別のページへのリンクのとき（.gseg に data-gseg-links）は、タブと同じく押した時点で札を先に動かす
// 貼り付いたときの下端は、親の要素の CSS 変数 --gtabs-stuck-bottom に書き出す（見出しなどをその下に続けて貼り付けるときに使う）
// 絞り込みのバーの検索欄の ✕（.gfilters__clear）は、文字を消して input を知らせる（各画面の絞り込みがそのまま動く）。
// バーに data-glass-scroll-on-change があると、貼り付いている間（一覧の途中）に入力・選択を変えたら（アイコンの並びは押したら）一覧の先頭へ戻す
// （戻った後は貼り付いていないので、続けて入力しても位置は動かない）
(function () {
    'use strict';
    if (window.biGlassTabs) return;

    const EDGE_BELOW = 18; // 貼り付いたサブタブの下端から、ぼかしを薄めていく長さ (px)
    const FOLLOW_GAP = 6; // タブと、その下に続けて貼り付く絞り込みのバーの間 (px)
    const items = [];

    function prevWithClass(el, className) {
        let node = el.previousElementSibling;
        while (node && !node.classList.contains(className)) node = node.previousElementSibling;
        return node;
    }

    function nextFollow(nav) {
        let node = nav.nextElementSibling;
        while (node && !node.hasAttribute('data-glass-follow')) node = node.nextElementSibling;
        return node;
    }

    function fitFilterBar(bar) {
        bar.querySelectorAll('.filter-form').forEach((form) => {
            const label = form.querySelector('.filter-form__label');
            const select = form.querySelector('.filter-form__select');
            if (!label || !select) return;
            if (label.offsetWidth) select.style.setProperty('--gf-pad', `${label.offsetLeft + label.offsetWidth + 7}px`);
            else select.style.removeProperty('--gf-pad');
        });
    }

    // 隠れている間（後から差し込む本文の読み込み中など）はラベルの幅が測れないので、バーの大きさが変わるたび（表示されたときを含む）に測り直す
    function fitFilters() {
        document.querySelectorAll('.gfilters').forEach((bar) => {
            fitFilterBar(bar);
            if (bar.__gfObserved || !('ResizeObserver' in window)) return;
            bar.__gfObserved = true;
            new ResizeObserver(() => fitFilterBar(bar)).observe(bar);
        });
    }

    function stickyTop(item) {
        return parseFloat(getComputedStyle(item.nav).top) || 0;
    }

    function movePill(item) {
        const active = item.nav.querySelector('.gtab.is-active');
        if (!item.pill || !active || !active.offsetWidth) return;
        item.pill.style.transform = `translate(${active.offsetLeft}px, ${active.offsetTop}px)`;
        item.pill.style.width = `${active.offsetWidth}px`;
        item.pill.style.height = `${active.offsetHeight}px`;
        // 最初の位置は動かさずに置き、その後の切り替えから滑らせる
        if (!item.pill.classList.contains('is-ready')) requestAnimationFrame(() => item.pill.classList.add('is-ready'));
    }

    function updateStuck(item) {
        if (!item.anchor) return;
        // 幅によって貼り付かない（.gfilters--pc-only など）ときは、貼り付いた扱いにしない（上のぼかしも出さない）
        const navStuck = !!(item.sticky && item.nav.offsetParent && item.anchor.getBoundingClientRect().top < item.top - 0.5);
        const followStuck = !!(item.follow && item.followSticky && item.follow.offsetParent
            && item.followAnchor.getBoundingClientRect().top < item.followTop - 0.5);
        if (navStuck === item.stuck && followStuck === item.followStuck) return;
        item.stuck = navStuck;
        item.followStuck = followStuck;
        item.nav.classList.toggle('is-stuck', navStuck);
        if (item.follow) item.follow.classList.toggle('is-stuck', followStuck);
        if (item.edge) {
            item.edge.classList.toggle('is-on', navStuck || followStuck);
            const bottom = followStuck ? item.followTop + item.follow.offsetHeight : item.top + item.nav.offsetHeight;
            item.edge.style.setProperty('--gtabs-edge-h', `${Math.round(bottom + EDGE_BELOW)}px`);
        }
    }

    // 貼り付いたときの下端（画面の上端から）。続けて貼り付くものがあれば、その下端
    function bottomOf(item) {
        if (item.follow && item.followSticky) return item.followTop + item.follow.offsetHeight;
        return item.sticky ? item.top + item.nav.offsetHeight : 0;
    }

    function measure(item) {
        item.top = stickyTop(item);
        item.sticky = getComputedStyle(item.nav).position === 'sticky';
        if (item.follow) {
            // 貼り付くかは CSS が幅で決める（.gfilters--pc-only など）ので、いったん top を外して見る。
            // タブが貼り付かない幅では、続くものがタブの代わりに一番上に貼り付く
            item.follow.style.top = '';
            item.followSticky = getComputedStyle(item.follow).position === 'sticky';
            item.followTop = item.sticky ? item.top + item.nav.offsetHeight + FOLLOW_GAP : item.top;
            if (item.followSticky) item.follow.style.top = `${item.followTop}px`;
        }
        const parent = item.nav.parentElement;
        if (parent) {
            if (item.sticky || item.followSticky) parent.style.setProperty('--gtabs-stuck-bottom', `${Math.round(bottomOf(item))}px`);
            else parent.style.removeProperty('--gtabs-stuck-bottom');
        }
        movePill(item);
        item.stuck = null; // 大きさが変わったので、ぼかす範囲も測り直す
        updateStuck(item);
    }

    function setup(nav) {
        if (nav.__glassTabs) return;
        const item = {
            nav,
            pill: nav.querySelector('.gtabs__pill'),
            edge: prevWithClass(nav, 'gtabs-edge'),
            anchor: prevWithClass(nav, 'gtabs-anchor'),
            follow: nextFollow(nav),
            followAnchor: null,
            followSticky: false,
            followStuck: false,
            followTop: 0,
            sticky: true,
            stuck: false,
            top: 0,
        };
        nav.__glassTabs = item;
        items.push(item);
        if (item.follow) {
            // 続くものが貼り付いたかを見るための印（高さ 0）
            item.followAnchor = document.createElement('div');
            item.followAnchor.className = 'gtabs-anchor gtabs-anchor--follow';
            item.followAnchor.setAttribute('aria-hidden', 'true');
            item.follow.before(item.followAnchor);
            item.follow.__glassFollowOf = item;
        }
        // is-active の付け替え（Alpine の :class）を見て札を動かす。札の style の変化は class ではないので拾わない
        let queued = false;
        new MutationObserver(() => {
            if (queued) return;
            queued = true;
            requestAnimationFrame(() => { queued = false; movePill(item); });
        }).observe(nav, { subtree: true, attributes: true, attributeFilter: ['class'] });
        if ('ResizeObserver' in window) {
            const ro = new ResizeObserver(() => measure(item));
            ro.observe(nav);
            if (item.follow) ro.observe(item.follow);
        }
        if (nav.hasAttribute('data-glass-tabs-links')) setupLinks(item);
        measure(item);
    }

    function setActive(nav, tab) {
        nav.querySelectorAll('.gtab').forEach((el) => {
            el.classList.toggle('is-active', el === tab);
            if (el === tab) el.setAttribute('aria-current', 'page');
            else el.removeAttribute('aria-current');
        });
    }

    function setupLinks(item) {
        const initial = item.nav.querySelector('.gtab.is-active');
        item.nav.addEventListener('click', (e) => {
            const tab = e.target.closest('a.gtab[href]');
            if (!tab) return;
            // 新しいタブで開くなど、このページから離れない押し方では動かさない
            if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
            // 今のページのタブは読み直さない
            if (tab.classList.contains('is-active')) { e.preventDefault(); return; }
            setActive(item.nav, tab);
        });
        window.addEventListener('pageshow', (e) => {
            if (e.persisted && initial) setActive(item.nav, initial);
        });
    }

    // ---- セグメント（.gseg）・アイコンの並び（.gslots__list） ----
    const segs = [];

    function moveSegPill(seg) {
        const pill = seg.__gsegPill;
        const active = seg.querySelector(seg.__gsegItem + '.is-active');
        if (!active || !active.offsetWidth) { pill.classList.remove('is-on'); return; }
        pill.style.transform = `translate(${active.offsetLeft}px, ${active.offsetTop}px)`;
        pill.style.width = `${active.offsetWidth}px`;
        pill.style.height = `${active.offsetHeight}px`;
        pill.classList.add('is-on');
        // 最初の位置は動かさずに置き、その後の切り替えから滑らせる
        if (!pill.classList.contains('is-ready')) requestAnimationFrame(() => pill.classList.add('is-ready'));
    }

    function setActiveSeg(seg, item) {
        seg.querySelectorAll('.gseg__item').forEach((el) => {
            el.classList.toggle('is-active', el === item);
            if (el === item) el.setAttribute('aria-current', 'page');
            else el.removeAttribute('aria-current');
        });
    }

    function setupSeg(seg, itemSelector = '.gseg__item', pillClass = 'gseg__pill') {
        if (seg.__gsegPill) return;
        seg.__gsegItem = itemSelector;
        const pill = document.createElement('span');
        pill.className = pillClass;
        pill.setAttribute('aria-hidden', 'true');
        seg.prepend(pill);
        seg.__gsegPill = pill;
        seg.classList.add('has-pill');
        segs.push(seg);
        // is-active の付け替え（Alpine の :class など）・項目の表示の切り替え（x-show・hidden）・作り直しを見て札を動かす。札自身の変化は見ない
        let queued = false;
        new MutationObserver((records) => {
            if (queued || records.every((r) => r.target === pill)) return;
            queued = true;
            requestAnimationFrame(() => { queued = false; moveSegPill(seg); });
        }).observe(seg, { subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'style', 'hidden'] });
        // 隠れていたものが表示されたとき・幅が変わって折り返したときにも合わせ直す
        if ('ResizeObserver' in window) new ResizeObserver(() => moveSegPill(seg)).observe(seg);
        if (seg.hasAttribute('data-gseg-links')) {
            const initial = seg.querySelector('.gseg__item.is-active');
            seg.addEventListener('click', (e) => {
                const item = e.target.closest('a.gseg__item[href]');
                if (!item) return;
                if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                if (item.classList.contains('is-active')) { e.preventDefault(); return; }
                setActiveSeg(seg, item);
            });
            window.addEventListener('pageshow', (e) => {
                if (e.persisted && initial) setActiveSeg(seg, initial);
            });
        }
        moveSegPill(seg);
    }

    document.addEventListener('click', (e) => {
        const clear = e.target.closest('.gfilters__clear');
        if (!clear) return;
        const input = clear.parentElement.querySelector('.form-input');
        if (!input) return;
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.focus();
    });

    function scrollIfStuck(e) {
        const el = e.target.closest('[data-glass-scroll-on-change]');
        if (!el) return;
        const own = el.__glassTabs;
        const of = el.__glassFollowOf;
        if (own && own.stuck) {
            window.biGlassTabs.scrollToTop(el);
        } else if (of && of.followStuck) {
            // 続けて貼り付いたものは、その位置（直前の印）へ戻す
            const target = of.followAnchor.getBoundingClientRect().top + window.scrollY - of.followTop;
            if (window.scrollY > target + 1) window.scrollTo({ top: target, behavior: 'auto' });
        }
    }
    document.addEventListener('input', scrollIfStuck);
    document.addEventListener('change', scrollIfStuck);
    document.addEventListener('click', (e) => { if (e.target.closest('.gslots__item')) scrollIfStuck(e); });

    function scan() {
        document.querySelectorAll('[data-glass-tabs]').forEach(setup);
        document.querySelectorAll('.gseg').forEach((seg) => setupSeg(seg));
        document.querySelectorAll('.gslots__list').forEach((list) => setupSeg(list, '.gslots__item', 'gslots__pill'));
        fitFilters();
    }

    let scrollQueued = false;
    window.addEventListener('scroll', () => {
        if (scrollQueued) return;
        scrollQueued = true;
        requestAnimationFrame(() => { scrollQueued = false; items.forEach(updateStuck); });
    }, { passive: true });
    window.addEventListener('resize', () => { fitFilters(); items.forEach(measure); segs.forEach(moveSegPill); });

    // Alpine が is-active を付けたあとにも合わせ直す（隠れていたサブタブが表示されたときなど）
    document.addEventListener('DOMContentLoaded', scan);
    document.addEventListener('alpine:initialized', () => { scan(); items.forEach(measure); segs.forEach(moveSegPill); });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { fitFilters(); items.forEach(measure); segs.forEach(moveSegPill); });

    function itemOf(nav) {
        const el = nav || document.querySelector('[data-glass-tabs]');
        if (!el) return null;
        setup(el);
        return el.__glassTabs;
    }

    window.biGlassTabs = {
        // スクロールしていれば、そのサブタブの先頭（貼り付いたサブタブのすぐ下）へ戻す（アニメーションなし）
        scrollToTop(nav) {
            const item = itemOf(nav);
            if (!item || !item.anchor) return;
            const target = item.anchor.getBoundingClientRect().top + window.scrollY - stickyTop(item);
            if (window.scrollY > target + 1) window.scrollTo({ top: target, behavior: 'auto' });
        },
        // 貼り付いたサブタブの下端（画面の上端から）。ページ内の見出しへ飛ぶときに、サブタブの裏に隠れないよう使う
        stickyBottom(nav) {
            const item = itemOf(nav);
            if (!item) return 0;
            item.top = stickyTop(item);
            return bottomOf(item);
        },
        refresh() {
            scan();
            items.forEach(measure);
        },
    };
})();
