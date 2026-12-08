/**
 * なんでも掲示板 Shell + Fragment 制御（Phase 2）
 */
(function () {
    'use strict';

    const AGO_UPDATE_INTERVAL_MS = 60000;
    const DEFAULT_FILTER = 'all';
    const STORAGE_KEY_TAB = 'generalBoardTab';
    const STORAGE_KEY_FILTER = 'generalBoardFilter';
    const VALID_TABS = new Set(['latest', 'trending', 'own', 'participated', 'liked']);

    // --- フィルター（B-119 段階4）: 表示するカテゴリーをチェックで選ぶ ---
    // 値の書き方はサーバーの _normalize_general_board_query と同じ。
    // "all"・カテゴリー1つ・"in-a-b"（これらだけ）・"ex-a-b"（これら以外）・"none"（何も選んでいない）。旧 "all_except_..." も読む。
    // 選んだものが半分以下なら「だけ」、それより多ければ「以外」で送る（カテゴリーが増えたとき、意図せず除かれないように）。
    // ブロスタ情報は選べない（「すべて」「以外」のときだけ出る）
    const FILTER_CATEGORIES = [
        ['chat', '雑談', 'Chat', 'ui/family_friendly.png'],
        ['question', '質問', 'Question', 'ui/mystery.png'],
        ['tournament', '大会', 'Tournament', 'mode_icons/challenge.png'],
        ['offtopic', 'オフトピック', 'Off Topic', 'ui/gameroom.png'],
        ['x', 'X', 'X', 'ui/x.png'],
        ['discord', 'Discord', 'Discord', 'ui/discord.svg'],
        ['youtube', 'YouTube', 'YouTube', 'ui/youtube.png'],
        ['tiktok', 'TikTok', 'TikTok', 'ui/tiktok_white.png'],
    ];
    const FILTER_KEYS = FILTER_CATEGORIES.map((c) => c[0]);
    const LEGACY_FILTER_EXCLUDES = {
        all_except_tournament: ['tournament'],
        all_except_offtopic: ['offtopic'],
        all_except_tournament_offtopic: ['tournament', 'offtopic'],
    };
    // 表示するカテゴリーの集合（読めない値は null）
    function shownCategories(filter) {
        const value = String(filter || '');
        if (value === 'all') return new Set(FILTER_KEYS);
        if (value === 'none') return new Set();
        if (LEGACY_FILTER_EXCLUDES[value]) return new Set(FILTER_KEYS.filter((k) => !LEGACY_FILTER_EXCLUDES[value].includes(k)));
        if (FILTER_KEYS.includes(value)) return new Set([value]);
        if (value === 'brawl_info') return new Set();
        const m = value.match(/^(in|ex)-([a-z_-]+)$/);
        if (!m) return null;
        const names = m[2].split('-');
        if (!names.every((n) => FILTER_KEYS.includes(n))) return null;
        return m[1] === 'in' ? new Set(names) : new Set(FILTER_KEYS.filter((k) => !names.includes(k)));
    }
    function encodeFilter(shown) {
        const picked = FILTER_KEYS.filter((k) => shown.has(k));
        if (picked.length === FILTER_KEYS.length) return 'all';
        if (!picked.length) return 'none';
        if (picked.length === 1) return picked[0];
        if (picked.length <= FILTER_KEYS.length / 2) return `in-${picked.join('-')}`;
        return `ex-${FILTER_KEYS.filter((k) => !shown.has(k)).join('-')}`;
    }
    function normalizeFilter(filter) {
        // ブロスタ情報（今は選べない）だけを見る古い値は、そのまま残す
        if (filter === 'brawl_info') return filter;
        const shown = shownCategories(filter);
        return shown ? encodeFilter(shown) : DEFAULT_FILTER;
    }
    function filterLabel(filter, lang) {
        const ja = lang === 'ja';
        if (filter === 'brawl_info') return ja ? 'ブロスタ情報' : 'Brawl Info';
        const shown = shownCategories(filter) || new Set(FILTER_KEYS);
        const name = (k) => { const c = FILTER_CATEGORIES.find((x) => x[0] === k); return ja ? c[1] : c[2]; };
        if (shown.size === FILTER_KEYS.length) return ja ? 'すべて表示' : 'Show All';
        if (!shown.size) return ja ? 'カテゴリー未選択' : 'No categories';
        const picked = FILTER_KEYS.filter((k) => shown.has(k));
        if (picked.length <= FILTER_KEYS.length / 2) {
            if (picked.length <= 2) return ja ? `${picked.map(name).join('・')}のみ` : `${picked.map(name).join(', ')} only`;
            return ja ? `${picked.length}件のカテゴリー` : `${picked.length} categories`;
        }
        const hidden = FILTER_KEYS.filter((k) => !shown.has(k)).map(name);
        if (hidden.length <= 2) return ja ? `${hidden.join('・')}以外` : `All but ${hidden.join(', ')}`;
        return ja ? `${hidden.length}件を除く` : `Excl. ${hidden.length}`;
    }

    // 検索（サーバー側 app/core/text_search.py と同じ規則で正規化する）
    const SEARCH_MAX_LENGTH = 50;
    const SEARCH_MAX_TERMS = 5;
    const MOBILE_MAX_WIDTH_QUERY = '(max-width: 539px)';
    const SEARCH_HIT_CLASS = 'general-board-search-hit';
    const HIGHLIGHTED_ATTR = 'data-search-highlighted';
    // 半角・全角の濁点／半濁点（直前の文字と合わせて NFKC する）
    const COMBINING_KANA_MARK_RE = /[\u3099\u309A\uFF9E\uFF9F]/;

    let fabCooldownTimer = null;
    let postDelegationBound = false;
    let filterControl = null; // フィルターのボタン（BIBoardFilter.attach）

    // フィルターのボタン: 「すべて表示」と、表示するカテゴリーのチェック（右に「すべて外す」／何も選んでいなければ「すべて選ぶ」）
    function bindFilterControl(lang) {
        const F = window.BIBoardFilter;
        const button = document.getElementById('boardFilterButton');
        if (!F || !button || filterControl) return;
        const ja = lang === 'ja';
        const current = () => (window.generalBoardFragment ? window.generalBoardFragment.filter : DEFAULT_FILTER);
        const apply = (shown) => window.generalBoardFragment?.setFilter(encodeFilter(shown));
        filterControl = F.attach(button, {
            label: () => filterLabel(current(), lang),
            state: () => {
                const filter = current();
                if (filter === 'none') return 'warn';
                return filter === DEFAULT_FILTER ? '' : 'on';
            },
            build(pop) {
                const shown = shownCategories(current()) || new Set();
                const all = shown.size === FILTER_KEYS.length;
                F.option(F.section(pop), {
                    label: ja ? 'すべて表示' : 'Show All',
                    on: all,
                    onClick: () => apply(new Set(FILTER_KEYS)),
                });
                const sec = F.section(pop);
                F.head(sec, ja ? '表示するカテゴリー' : 'Categories to show',
                    shown.size ? (ja ? 'すべて外す' : 'Clear all') : (ja ? 'すべて選択' : 'Select all'),
                    () => apply(shown.size ? new Set() : new Set(FILTER_KEYS)));
                FILTER_CATEGORIES.forEach(([key, nameJa, nameEn, icon]) => {
                    F.option(sec, {
                        label: ja ? nameJa : nameEn,
                        icon: `/static/images/${icon}`,
                        iconClass: `board-filter-opt__icon--${key}`,
                        on: shown.has(key),
                        multi: true,
                        onClick: () => {
                            const next = new Set(shown);
                            if (next.has(key)) next.delete(key); else next.add(key);
                            apply(next);
                        },
                    });
                });
            },
        });
        // 何も選んでいないときの箱の「すべて表示に戻す」（フラグメントの中）
        document.addEventListener('click', (event) => {
            if (event.target.closest('[data-board-filter-all]')) window.generalBoardFragment?.setFilter(DEFAULT_FILTER);
        });
    }

    /** NFKC → ASCII 大文字を小文字 → カタカナをひらがな */
    function normalizeSearchText(text) {
        let out = '';
        for (const ch of String(text).normalize('NFKC')) {
            const code = ch.codePointAt(0);
            if (code >= 0x41 && code <= 0x5A) out += String.fromCharCode(code + 0x20);
            else if (code >= 0x30A1 && code <= 0x30F6) out += String.fromCharCode(code - 0x60);
            else out += ch;
        }
        return out;
    }

    function normalizeQuery(q) {
        return String(q || '').trim().slice(0, SEARCH_MAX_LENGTH).trim();
    }

    function isUserSearch(q) {
        return q.startsWith('@') || q.startsWith('＠');
    }

    /** 本文検索の語（正規化済み）。@検索や空の場合は空配列 */
    function getSearchTerms(q) {
        const normalizedQuery = normalizeQuery(q);
        if (!normalizedQuery || isUserSearch(normalizedQuery)) return [];
        const terms = [];
        for (const part of normalizedQuery.replace(/\u3000/g, ' ').split(/\s+/)) {
            const term = normalizeSearchText(part);
            if (!term.trim() || terms.includes(term)) continue;
            terms.push(term);
            if (terms.length >= SEARCH_MAX_TERMS) break;
        }
        return terms;
    }

    /**
     * テキストを正規化し、正規化後の各文字が元テキストのどの範囲に対応するかを返す。
     * 濁点などの結合文字は直前の文字とまとめて正規化する（ｶﾞ → が）。
     */
    function buildNormalizedIndex(text) {
        let normalized = '';
        const starts = [];
        const ends = [];
        const chars = Array.from(text);
        let pos = 0;
        for (let i = 0; i < chars.length; i++) {
            let cluster = chars[i];
            while (i + 1 < chars.length && COMBINING_KANA_MARK_RE.test(chars[i + 1])) {
                cluster += chars[++i];
            }
            const start = pos;
            pos += cluster.length;
            const normalizedCluster = normalizeSearchText(cluster);
            for (let j = 0; j < normalizedCluster.length; j++) {
                starts.push(start);
                ends.push(pos);
            }
            normalized += normalizedCluster;
        }
        return { normalized, starts, ends };
    }

    function findHitRanges(text, terms) {
        const { normalized, starts, ends } = buildNormalizedIndex(text);
        const ranges = [];
        terms.forEach((term) => {
            let from = 0;
            while (term && from <= normalized.length - term.length) {
                const index = normalized.indexOf(term, from);
                if (index < 0) break;
                ranges.push([starts[index], ends[index + term.length - 1]]);
                from = index + term.length;
            }
        });
        ranges.sort((a, b) => a[0] - b[0]);
        const merged = [];
        ranges.forEach(([start, end]) => {
            const last = merged[merged.length - 1];
            if (last && start <= last[1]) last[1] = Math.max(last[1], end);
            else merged.push([start, end]);
        });
        return merged;
    }

    function highlightTextNode(node, terms) {
        const text = node.nodeValue;
        const ranges = findHitRanges(text, terms);
        if (!ranges.length) return null;
        const fragment = document.createDocumentFragment();
        let firstMark = null;
        let cursor = 0;
        ranges.forEach(([start, end]) => {
            if (start > cursor) fragment.appendChild(document.createTextNode(text.slice(cursor, start)));
            const mark = document.createElement('mark');
            mark.className = SEARCH_HIT_CLASS;
            mark.textContent = text.slice(start, end);
            fragment.appendChild(mark);
            if (!firstMark) firstMark = mark;
            cursor = end;
        });
        if (cursor < text.length) fragment.appendChild(document.createTextNode(text.slice(cursor)));
        node.parentNode.replaceChild(fragment, node);
        return firstMark;
    }

    /** 投稿カードのコメント内の検索ヒット箇所を蛍光ペン風にハイライトする（再実行しても二重にならない） */
    function highlightSearchHits(root, q) {
        const terms = getSearchTerms(q);
        if (!root || !terms.length) return;
        root.querySelectorAll(`.post-card__comment-text:not([${HIGHLIGHTED_ATTR}])`).forEach((el) => {
            el.setAttribute(HIGHLIGHTED_ATTR, '1');
            const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
            const textNodes = [];
            while (walker.nextNode()) textNodes.push(walker.currentNode);
            let firstMark = null;
            textNodes.forEach((node) => {
                const mark = highlightTextNode(node, terms);
                if (!firstMark) firstMark = mark;
            });
            // 最初のヒットがスクロール領域外なら、領域内だけをスクロールして見せる
            const scrollArea = el.closest('.post-card__host-info-scroll-area');
            if (firstMark && scrollArea && scrollArea.scrollHeight > scrollArea.clientHeight) {
                const markTop = firstMark.getBoundingClientRect().top - scrollArea.getBoundingClientRect().top + scrollArea.scrollTop;
                if (markTop + firstMark.offsetHeight > scrollArea.clientHeight) {
                    scrollArea.scrollTop = Math.max(0, markTop - 8);
                }
            }
        });
    }

    function isMobileLayout() {
        return window.matchMedia?.(MOBILE_MAX_WIDTH_QUERY).matches ?? false;
    }

    function isSearchRowOpen() {
        return Boolean(document.getElementById('generalSearchForm')?.closest('.gfilters')?.classList.contains('is-search-open'));
    }

    function setSearchRowOpen(open, { focus = false } = {}) {
        const form = document.getElementById('generalSearchForm');
        const toggle = document.getElementById('generalSearchToggle');
        // スマホは絞り込みのバーの2段目に検索欄を開く（board_shell.css）
        form?.closest('.gfilters')?.classList.toggle('is-search-open', open);
        if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open && focus) {
            document.getElementById('generalSearchInput')?.focus();
        }
    }

    function readStoredPref(key, validValues) {
        try {
            const value = localStorage.getItem(key);
            if (value && validValues.has(value)) return value;
        } catch {
            /* ignore */
        }
        return null;
    }

    function writeStoredPrefs(tab, filter) {
        try {
            if (VALID_TABS.has(tab)) localStorage.setItem(STORAGE_KEY_TAB, tab);
            if (shownCategories(filter) || filter === 'brawl_info') localStorage.setItem(STORAGE_KEY_FILTER, filter);
        } catch {
            /* ignore */
        }
    }

    function parseUtcDatetime(str) {
        if (!str) return null;
        const normalized = str.includes('T') ? str : str.replace(' ', 'T');
        const date = new Date(normalized);
        return Number.isNaN(date.getTime()) ? null : date;
    }

    function formatPostAgoText(createdAt, lang) {
        const created = typeof createdAt === 'string' ? parseUtcDatetime(createdAt) : createdAt;
        if (!created) return '';

        const seconds = Math.floor((Date.now() - created.getTime()) / 1000);
        const days = Math.floor(seconds / 86400);
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.floor(seconds / 60);

        if (lang === 'ja') {
            if (days >= 10) return `${days}日前`;
            if (days) return `${days}日 ${hours - days * 24}時間前`;
            if (hours >= 10) return `${hours}時間前`;
            if (hours) return `${hours}時間 ${minutes - hours * 60}分前`;
            if (minutes) return `${minutes}分前`;
            return 'たった今';
        }

        if (days >= 10) return `${days}d ago`;
        if (days) return `${days}d ${hours - days * 24}h ago`;
        if (hours >= 10) return `${hours}h ago`;
        if (hours) return `${hours}h ${minutes - hours * 60}m ago`;
        if (minutes) return `${minutes}m ago`;
        return 'Just Now';
    }

    function formatPostedAtTitle(postedAt, lang) {
        const date = parseUtcDatetime(postedAt);
        if (!date) return '';
        const pad = (n) => String(n).padStart(2, '0');
        const text = `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
        return lang === 'ja' ? `投稿: ${text}` : `Posted: ${text}`;
    }

    function updatePostAgoTexts(root, lang) {
        if (!root) return;
        root.querySelectorAll('.post-card__ago-value[data-created-at]').forEach((el) => {
            const text = formatPostAgoText(el.dataset.createdAt, lang);
            if (!text) return;
            // 変わった数字だけ入れ替える（board_shell.js）
            if (window.BoardShell) window.BoardShell.setAgo(el, text);
            else el.textContent = text;
        });
        // リポストした投稿は、元の投稿日時をマウスを乗せたときに出す（端末の時刻で）
        root.querySelectorAll('.post-card__ago-text--reposted[data-posted-at]:not([title])').forEach((el) => {
            el.title = formatPostedAtTitle(el.dataset.postedAt, lang);
        });
        // リポストボタンは時間がたつと押せるようになるため、表示時刻と一緒に更新する
        if (window.BIRepost) {
            root.querySelectorAll('.post-card__repost-button').forEach((btn) => {
                window.BIRepost.applyState(btn, 'is-unavailable');
            });
        }
    }

    function scheduleFabCooldownRelease(fab, seconds) {
        if (!fab || seconds <= 0) return;
        fab.classList.add('disabled');
        fab.dataset.cooldown = String(seconds);
        if (fabCooldownTimer) clearTimeout(fabCooldownTimer);
        fabCooldownTimer = setTimeout(() => {
            fab.classList.remove('disabled');
            fab.dataset.cooldown = '0';
            fabCooldownTimer = null;
        }, seconds * 1000);
    }

    function injectFragmentScripts(container) {
        container.querySelectorAll('script').forEach((oldScript) => {
            const newScript = document.createElement('script');
            [...oldScript.attributes].forEach((attr) => newScript.setAttribute(attr.name, attr.value));
            if (!oldScript.src) {
                newScript.textContent = oldScript.textContent;
                oldScript.parentNode.replaceChild(newScript, oldScript);
            } else {
                oldScript.remove();
            }
        });
    }

    function buildQueryString(params) {
        const searchParams = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => {
            if (value !== undefined && value !== null) {
                searchParams.set(key, String(value));
            }
        });
        return searchParams.toString();
    }

    function reloadPostsFromFragment() {
        if (window.generalBoardFragment) {
            return window.generalBoardFragment.reloadPosts();
        }
        return Promise.resolve();
    }

    window.generalBoardFragmentLoader = function generalBoardFragmentLoader(config) {
        const {
            fragmentBaseUrl,
            lang,
            tab: initialTab,
            filter: initialFilter,
            q: initialQuery = '',
            limit,
            region,
            eliminateDuplicates,
        } = config;

        let abortController = null;
        let agoIntervalId = null;
        let loadId = 0;

        const stopAgoUpdater = () => {
            if (agoIntervalId) {
                clearInterval(agoIntervalId);
                agoIntervalId = null;
            }
        };

        const startAgoUpdater = (container) => {
            stopAgoUpdater();
            updatePostAgoTexts(container, lang);
            agoIntervalId = setInterval(() => updatePostAgoTexts(container, lang), AGO_UPDATE_INTERVAL_MS);
        };

        const loader = {
            isLoading: true,
            hasError: false,
            tab: initialTab,
            filter: normalizeFilter(initialFilter),
            q: normalizeQuery(initialQuery),
            limit,
            region,
            eliminateDuplicates,

            getQueryParams() {
                return {
                    tab: this.tab,
                    filter: this.filter,
                    q: this.q || undefined,
                    limit: this.limit,
                    region: this.region,
                    eliminate_duplicates: String(this.eliminateDuplicates).toLowerCase(),
                };
            },

            buildFragmentUrl() {
                return `${fragmentBaseUrl}?${buildQueryString(this.getQueryParams())}`;
            },

            buildShellUrl() {
                return `${window.location.pathname}?${buildQueryString(this.getQueryParams())}`;
            },

            syncShellUi() {
                document.querySelectorAll('[data-board-tab]').forEach((link) => {
                    link.classList.toggle('is-active', link.dataset.boardTab === this.tab);
                });

                const filterSelect = document.getElementById('filterSelect');
                const tabInput = document.querySelector('#filterForm input[name="tab"]');
                const filterQueryInput = document.querySelector('#filterForm input[name="q"]');
                if (filterSelect) filterSelect.value = this.filter;
                if (tabInput) tabInput.value = this.tab;
                filterControl?.refresh();
                if (filterQueryInput) filterQueryInput.value = this.q;

                const searchInput = document.getElementById('generalSearchInput');
                const clearButton = document.getElementById('generalSearchClear');
                const toggle = document.getElementById('generalSearchToggle');
                if (searchInput) searchInput.value = this.q;
                if (clearButton) clearButton.hidden = !(this.q || searchInput?.value);
                if (toggle) toggle.classList.toggle('is-active', Boolean(this.q));
                if (this.q) setSearchRowOpen(true);
            },

            applyStateFromUrl() {
                const params = new URLSearchParams(window.location.search);
                this.tab = params.get('tab') || initialTab || 'latest';
                this.filter = normalizeFilter(params.get('filter') || initialFilter || DEFAULT_FILTER);
                this.q = normalizeQuery(params.get('q'));
            },

            persistPrefs() {
                writeStoredPrefs(this.tab, this.filter);
            },

            // soft: 一覧を残したまま取り直す（更新ボタン・引っ張って更新・削除のあとなど）。仮のカードは出さない
            async load({ updateHistory = false, soft = false } = {}) {
                if (abortController) abortController.abort();
                abortController = new AbortController();
                const signal = abortController.signal;
                const currentLoadId = ++loadId;

                window.BoardShell?.beforeLoad({ soft });
                this.isLoading = !soft;
                this.hasError = false;
                this.persistPrefs();

                try {
                    const response = await fetch(this.buildFragmentUrl(), {
                        credentials: 'same-origin',
                        signal,
                    });
                    if (!response.ok) throw new Error(`HTTP ${response.status}`);

                    const html = await response.text();
                    if (!html || !html.trim()) throw new Error('Empty response');

                    const container = this.$refs.content;
                    if (!container) throw new Error('No content container');

                    stopAgoUpdater();
                    const prev = soft ? window.BoardShell?.snapshot(container) : null;
                    container.innerHTML = html;
                    injectFragmentScripts(container);
                    // 投稿の間の AdSense の広告枠（adsense_units.js）
                    window.biScanAdUnits?.(container);
                    startAgoUpdater(container);
                    highlightSearchHits(container, this.q);
                    this.syncShellUi();
                    window.BoardShell?.afterRender(container, { soft, prev });

                    if (updateHistory) {
                        history.pushState({ generalBoard: this.getQueryParams() }, '', this.buildShellUrl());
                    }
                } catch (error) {
                    if (error.name === 'AbortError') return;
                    console.error('Board fragment load error:', error);
                    // 更新に失敗したときは、今の一覧を残してお知らせだけ出す
                    if (soft && window.BoardShell) {
                        window.BoardShell.softError();
                        return;
                    }
                    this.hasError = true;
                    stopAgoUpdater();
                } finally {
                    if (currentLoadId === loadId) {
                        this.isLoading = false;
                    }
                }
            },

            reloadPosts() {
                return this.load({ updateHistory: false, soft: true });
            },

            setTab(newTab) {
                if (newTab === this.tab) {
                    return this.reloadPosts();
                }
                this.tab = newTab;
                return this.load({ updateHistory: true });
            },

            setFilter(newFilter) {
                const next = normalizeFilter(newFilter);
                if (next === this.filter) return Promise.resolve();
                this.filter = next;
                filterControl?.refresh();
                return this.load({ updateHistory: true });
            },

            setSearch(newQuery) {
                const q = normalizeQuery(newQuery);
                if (q === this.q) {
                    this.syncShellUi();
                    return Promise.resolve();
                }
                this.q = q;
                return this.load({ updateHistory: true });
            },

            navigateAfterPost(postedCategory) {
                if (this.tab !== 'own') {
                    this.tab = 'latest';
                }
                // 投稿後は自分の投稿が見えるよう検索を解除する
                this.q = '';
                // 投稿したカテゴリーを表示していなければ、表示するカテゴリーに足す（選べないカテゴリーなら「すべて表示」）
                const shown = shownCategories(this.filter);
                if (!shown || !FILTER_KEYS.includes(postedCategory)) {
                    if (this.filter !== postedCategory) this.filter = DEFAULT_FILTER;
                } else if (!shown.has(postedCategory)) {
                    shown.add(postedCategory);
                    this.filter = encodeFilter(shown);
                }
                return this.load({ updateHistory: true });
            },

            init() {
                window.generalBoardFragment = this;
                window.BoardShell?.attach(this);

                const params = new URLSearchParams(window.location.search);
                // 検索状態は URL のみで保持する（localStorage には保存しない）
                this.q = normalizeQuery(params.get('q'));
                if (!params.has('tab')) {
                    const storedTab = readStoredPref(STORAGE_KEY_TAB, VALID_TABS);
                    if (storedTab) this.tab = storedTab;
                }
                if (!params.has('filter')) {
                    let storedFilter = null;
                    try { storedFilter = localStorage.getItem(STORAGE_KEY_FILTER); } catch { /* ignore */ }
                    if (storedFilter && (shownCategories(storedFilter) || storedFilter === 'brawl_info')) {
                        this.filter = normalizeFilter(storedFilter);
                    }
                }

                this.persistPrefs();
                this.syncShellUi();
                history.replaceState({ generalBoard: this.getQueryParams() }, '', this.buildShellUrl());
                return this.load({ updateHistory: false }).then(() => {
                    return window.BoardFragmentPagination?.restoreAfterChat?.(this);
                });
            },
        };

        if (window.BoardFragmentPagination) {
            return window.BoardFragmentPagination.enhanceBoardFragmentLoader(loader, {
                fragmentBaseUrl,
                lang,
                // 「さらに表示」で追加されたカードにも検索ハイライトを付ける
                updatePostAgoTexts: (root, currentLang) => {
                    updatePostAgoTexts(root, currentLang);
                    highlightSearchHits(root, loader.q);
                },
                getContentRoot: () => document.querySelector('#general-board-posts-root [x-ref="content"]'),
            });
        }
        return loader;
    };

    function bindPostActionDelegation(config) {
        if (postDelegationBound) return;
        const root = document.getElementById('general-board-posts-root');
        if (!root) return;

        const { lang, blockUserUrl } = config;
        postDelegationBound = true;

        const searchByAuthor = (authorEl) => {
            const name = authorEl?.dataset.authorName;
            if (!name || !window.generalBoardFragment) return;
            setSearchRowOpen(true);
            window.generalBoardFragment.setSearch(`@${name}`);
        };
        root.addEventListener('keydown', (event) => {
            if (event.key !== 'Enter' && event.key !== ' ') return;
            const authorEl = event.target.closest('.general-post-card__author-name[data-author-name]');
            if (!authorEl) return;
            event.preventDefault();
            searchByAuthor(authorEl);
        });

        root.addEventListener('click', async (event) => {
            const authorEl = event.target.closest('.general-post-card__author-name[data-author-name]');
            if (authorEl) {
                searchByAuthor(authorEl);
                return;
            }

            const deleteBtn = event.target.closest('.post-card__delete-button');
            if (deleteBtn) {
                const postId = deleteBtn.dataset.postId;
                const msg = lang === 'ja' ? 'この投稿を削除しますか？' : 'Delete this post?';
                if (!confirm(msg)) return;
                try {
                    const response = await fetch(`/${lang}/boards/posts/${postId}`, { method: 'DELETE' });
                    if (response.ok) {
                        window.biNotice(lang === 'ja' ? '投稿を削除しました' : 'Post deleted');
                        await reloadPostsFromFragment();
                    } else {
                        const errorData = await response.json().catch(() => ({}));
                        window.biNotice.fail(lang === 'ja' ? '投稿を削除できませんでした' : "Couldn't delete the post", errorData.detail);
                    }
                } catch {
                    window.biNotice.net();
                }
                return;
            }

            const reportBtn = event.target.closest('.post-card__report-button');
            if (reportBtn) {
                const reportModalOverlay = document.getElementById('report-modal-overlay');
                const reportModalSubmitBtn = document.getElementById('report-modal-submit-btn');
                const reportCategorySelect = document.getElementById('report-category');
                const reportTextForm = document.getElementById('report-text-form');
                if (!reportModalOverlay) return;
                reportModalOverlay.dataset.postId = reportBtn.dataset.postId;
                if (reportCategorySelect) reportCategorySelect.value = '';
                if (reportTextForm) reportTextForm.value = '';
                if (reportModalSubmitBtn) reportModalSubmitBtn.disabled = true;
                document.body.classList.add('modal-open');
                reportModalOverlay.classList.add('active');
                return;
            }

            const blockBtn = event.target.closest('.post-card__block-button');
            if (blockBtn) {
                const msg = lang === 'ja'
                    ? 'このユーザーをブロックしますか？\nブロックすると、このユーザーの投稿が非表示になります。'
                    : 'Block this user?\nTheir posts will be hidden.';
                if (!confirm(msg)) return;
                try {
                    const response = await fetch(blockUserUrl, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            blocked_user_id: blockBtn.dataset.blockedUserId || null,
                            blocked_anonymous_id: blockBtn.dataset.blockedAnonymousId || null,
                            source_post_id: blockBtn.dataset.sourcePostId
                                ? parseInt(blockBtn.dataset.sourcePostId, 10)
                                : null,
                        }),
                    });
                    if (response.ok) {
                        window.biNotice(lang === 'ja' ? 'ユーザーをブロックしました' : 'Blocked the user');
                        await reloadPostsFromFragment();
                    } else {
                        window.biNotice.fail(lang === 'ja' ? 'ブロックできませんでした' : "Couldn't block");
                    }
                } catch {
                    window.biNotice.net();
                }
                return;
            }

            const repostBtn = event.target.closest('.post-card__repost-button[data-post-id]');
            if (repostBtn) {
                if (!window.BIRepost) return;
                const result = await window.BIRepost.run(repostBtn, lang);
                // 「最新」の上に移るので一覧を読み直す（ほかの自分の投稿のボタンの状態も更新される）
                if (result) await reloadPostsFromFragment();
                return;
            }

            const goodBtn = event.target.closest('.post-card__good-button[data-post-id]');
            if (goodBtn) {
                if (goodBtn.classList.contains('disabled') || goodBtn.dataset.processing === '1') return;
                const postId = goodBtn.dataset.postId;
                const countEl = goodBtn.querySelector('.post-card__good-button-count');
                if (!postId || !countEl) return;

                goodBtn.dataset.processing = '1';
                // 押した瞬間に見た目を変える（失敗したら戻す）
                const wasActive = goodBtn.classList.contains('active');
                const before = Number(countEl.dataset.count ?? countEl.textContent) || 0;
                const setGood = (active, count) => {
                    goodBtn.classList.toggle('active', active);
                    if (window.BoardShell) window.BoardShell.setCount(countEl, count);
                    else countEl.textContent = String(count);
                };
                setGood(!wasActive, Math.max(0, before + (wasActive ? -1 : 1)));
                try {
                    const response = await fetch(`/${lang}/boards/posts/${postId}/good`, { method: 'POST' });
                    if (!response.ok) {
                        setGood(wasActive, before);
                        if (response.status === 401) {
                            if (window.BINeedLogin) window.BINeedLogin.open('like'); else location.href = `/${lang}/login?next=${encodeURIComponent(location.pathname + location.search)}`;
                        } else {
                            window.biNotice(lang === 'ja'
                                ? 'いいねできませんでした\n投稿が削除された可能性があります'
                                : "Couldn't like the post\nIt may have been deleted", 'ng');
                        }
                        return;
                    }

                    const data = await response.json();
                    setGood(Boolean(data.is_up_voted_by_current_user), data.up_vote_count ?? 0);
                } catch {
                    setGood(wasActive, before);
                    window.biNotice.net();
                } finally {
                    goodBtn.dataset.processing = '0';
                }
            }
        });
    }

    function bindShellControls(config) {
        const { checkPostPermissionUrl, lang } = config;

        document.querySelectorAll('[data-board-tab]').forEach((link) => {
            link.addEventListener('click', (event) => {
                event.preventDefault();
                const tab = link.dataset.boardTab;
                if (window.generalBoardFragment && tab) {
                    window.generalBoardFragment.setTab(tab);
                }
            });
        });

        const filterForm = document.getElementById('filterForm');
        bindFilterControl(lang);
        if (filterForm) {
            filterForm.addEventListener('submit', (event) => {
                event.preventDefault();
            });
        }

        const searchForm = document.getElementById('generalSearchForm');
        const searchInput = document.getElementById('generalSearchInput');
        const searchClear = document.getElementById('generalSearchClear');
        const searchToggle = document.getElementById('generalSearchToggle');
        if (searchForm && searchInput) {
            searchForm.addEventListener('submit', (event) => {
                event.preventDefault();
                if (!window.generalBoardFragment) return;
                window.generalBoardFragment.setSearch(searchInput.value);
                // スマホではキーボードを閉じて結果を見やすくする
                if (isMobileLayout()) searchInput.blur();
            });
            searchInput.addEventListener('input', () => {
                if (searchClear) searchClear.hidden = !(searchInput.value || window.generalBoardFragment?.q);
            });
        }
        if (searchClear && searchInput) {
            searchClear.addEventListener('click', () => {
                searchInput.value = '';
                searchClear.hidden = true;
                if (isMobileLayout()) setSearchRowOpen(false);
                else searchInput.focus();
                window.generalBoardFragment?.setSearch('');
            });
        }
        if (searchToggle && searchForm) {
            searchToggle.addEventListener('click', () => {
                const willOpen = !isSearchRowOpen();
                if (willOpen) {
                    setSearchRowOpen(true, { focus: true });
                    return;
                }
                // 閉じるときは検索も解除する（非表示のまま絞り込まれた状態を残さない）
                setSearchRowOpen(false);
                if (searchInput) searchInput.value = '';
                if (searchClear) searchClear.hidden = true;
                window.generalBoardFragment?.setSearch('');
            });
        }

        // 更新ボタン・引っ張って更新は board_shell.js（一覧を残したまま reloadPosts で取り直す）

        window.addEventListener('popstate', (event) => {
            // モーダルを戻る操作で閉じた場合は一覧を読み込み直さない
            if (window.BrawlInsightsModalBack?.consumePopState(event)) return;
            if (!window.generalBoardFragment) return;
            if (event.state?.generalBoard) {
                const state = event.state.generalBoard;
                window.generalBoardFragment.tab = state.tab || 'latest';
                window.generalBoardFragment.filter = state.filter || DEFAULT_FILTER;
                window.generalBoardFragment.q = normalizeQuery(state.q);
            } else {
                window.generalBoardFragment.applyStateFromUrl();
            }
            window.generalBoardFragment.load({ updateHistory: false });
        });

        const fab = document.getElementById('fab');
        if (fab) {
            const cooldown = parseInt(fab.dataset.cooldown, 10);
            if (cooldown > 0) scheduleFabCooldownRelease(fab, cooldown);

            if (!fab.classList.contains('fab--grayed-out')) {
                fab.addEventListener('click', async () => {
                    try {
                        const response = await fetch(checkPostPermissionUrl);
                        const data = await response.json();
                        if (data.is_permitted) {
                            document.dispatchEvent(new CustomEvent('general-board:open-post-modal'));
                        } else if (data.cooldown > 0) {
                            const minutes = Math.floor(data.cooldown / 60);
                            const seconds = data.cooldown % 60;
                            const ja = config.lang === 'ja';
                            const wait = minutes > 0 ? (ja ? `${minutes}分${seconds}秒` : `${minutes}m ${seconds}s`) : (ja ? `${seconds}秒` : `${seconds}s`);
                            window.biNotice(ja ? `あと${wait}で投稿できます` : `You can post again in ${wait}`, 'info');
                        } else {
                            document.dispatchEvent(new CustomEvent('general-board:post-restricted'));
                        }
                    } catch {
                        window.biNotice.net();
                    }
                });
            }
        }
    }

    window.initGeneralBoardShell = function initGeneralBoardShell(config) {
        bindPostActionDelegation(config);
        bindShellControls(config);
    };

    window.scheduleGeneralBoardFabCooldown = scheduleFabCooldownRelease;

    window.navigateGeneralBoardAfterPost = function navigateGeneralBoardAfterPost(postedCategory) {
        if (window.generalBoardFragment) {
            return window.generalBoardFragment.navigateAfterPost(postedCategory);
        }
        return Promise.resolve();
    };

    window.fetchGeneralBoardCooldown = async function fetchGeneralBoardCooldown(checkPostPermissionUrl) {
        try {
            const response = await fetch(checkPostPermissionUrl);
            const data = await response.json();
            return data.cooldown > 0 ? data.cooldown : 0;
        } catch {
            return 0;
        }
    };
})();
