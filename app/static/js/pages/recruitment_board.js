/**
 * フレンド/クラブ募集掲示板 Shell + Fragment 制御（Phase 2）
 */
(function () {
    'use strict';

    const AGO_UPDATE_INTERVAL_MS = 60000;
    const STORAGE_KEY_FILTER = {
        friend: 'friendBoardFilter',
        club: 'clubBoardFilter',
    };
    const STORAGE_KEY_ONLY_JOINABLE = {
        friend: 'friendBoardOnlyJoinable',
        club: 'clubBoardOnlyJoinable',
    };
    const STORAGE_KEY_ELIMINATE = {
        friend: 'friendBoardEliminateDuplicates',
        club: 'clubBoardEliminateDuplicates',
    };
    // フィルター（B-119 段階4）: 表示する投稿（filter）と、連投を排除して表示（eliminateDuplicates。はじめはオン）を別々に選ぶ。
    // 旧: 1つの値だった「連投を排除して表示」（filter=eliminate_duplicates）は、表示する投稿を「すべて」にして連投の排除をオンにする
    const VALID_FILTERS = new Set(['all', 'only_participated_threads', 'only_own_posts']);
    const LEGACY_ELIMINATE_FILTER = 'eliminate_duplicates';
    let filterControl = null; // フィルターのボタン（BIBoardFilter.attach）

    const fabCooldownTimers = {};
    const postDelegationBound = {};

    function readStoredPref(key, validValues) {
        try {
            const value = localStorage.getItem(key);
            if (value && validValues.has(value)) return value;
        } catch {
            /* ignore */
        }
        return null;
    }

    function readStoredBool(key) {
        try {
            const value = localStorage.getItem(key);
            if (value === 'true') return true;
            if (value === 'false') return false;
        } catch {
            /* ignore */
        }
        return null;
    }

    function writeStoredPrefs(boardType, loader) {
        try {
            if (VALID_FILTERS.has(loader.filter)) {
                localStorage.setItem(STORAGE_KEY_FILTER[boardType], loader.filter);
            }
            localStorage.setItem(STORAGE_KEY_ONLY_JOINABLE[boardType], String(Boolean(loader.onlyJoinable)));
            localStorage.setItem(STORAGE_KEY_ELIMINATE[boardType], String(Boolean(loader.eliminateDuplicates)));
        } catch {
            /* ignore */
        }
    }

    function normalizeRecruitmentFilter(filter, onlyJoinable) {
        if (filter === 'only_can_participate') {
            return { filter: 'all', onlyJoinable: true };
        }
        if (!VALID_FILTERS.has(filter)) {
            return { filter: 'all', onlyJoinable: Boolean(onlyJoinable) };
        }
        return { filter, onlyJoinable: Boolean(onlyJoinable) };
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

    function updatePostAgoTexts(root, lang) {
        if (!root) return;
        root.querySelectorAll('.post-card__ago-text[data-created-at]').forEach((el) => {
            const text = formatPostAgoText(el.dataset.createdAt, lang);
            if (!text) return;
            // 変わった数字だけ入れ替える（board_shell.js）
            if (window.BoardShell) window.BoardShell.setAgo(el, text);
            else el.textContent = text;
        });
    }

    function scheduleFabCooldownRelease(boardType, fab, seconds) {
        if (!fab || seconds <= 0) return;
        fab.classList.add('disabled');
        fab.dataset.cooldown = String(seconds);
        if (fabCooldownTimers[boardType]) clearTimeout(fabCooldownTimers[boardType]);
        fabCooldownTimers[boardType] = setTimeout(() => {
            fab.classList.remove('disabled');
            fab.dataset.cooldown = '0';
            fabCooldownTimers[boardType] = null;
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

    function getFragment(boardType) {
        return window.recruitmentBoardFragments?.[boardType] || null;
    }

    function reloadPostsFromFragment(boardType) {
        const fragment = getFragment(boardType);
        if (fragment) return fragment.reloadPosts();
        return Promise.resolve();
    }

    function parseBoardStateFromParams(params, defaults) {
        const oj = params.get('only_joinable');
        let onlyJoinable = oj === 'true' || oj === '1';
        const normalized = normalizeRecruitmentFilter(
            params.get('filter') || defaults.filter || 'all',
            onlyJoinable,
        );
        let filter = normalized.filter;
        onlyJoinable = normalized.onlyJoinable;

        const eliminateParam = params.get('eliminate_duplicates');
        let eliminateDuplicates = eliminateParam === 'true' || eliminateParam === '1';
        if (params.get('filter') === LEGACY_ELIMINATE_FILTER) {
            eliminateDuplicates = true;
        } else if (eliminateParam === null && defaults.eliminateDuplicates !== undefined) {
            // URLに無い場合は現状維持用のデフォルトを使う（applyStateFromUrl）
            eliminateDuplicates = Boolean(defaults.eliminateDuplicates);
        }
        return { filter, eliminateDuplicates, onlyJoinable };
    }

    window.recruitmentBoardFragmentLoader = function recruitmentBoardFragmentLoader(config) {
        const {
            boardType,
            stateKey,
            fragmentBaseUrl,
            lang,
            filter: initialFilter,
            limit,
            region,
            eliminateDuplicates: initialEliminateDuplicates,
            onlyJoinable: initialOnlyJoinable,
        } = config;

        const normalizedInitial = normalizeRecruitmentFilter(
            initialFilter || 'all',
            Boolean(initialOnlyJoinable),
        );
        const initialEliminate = initialFilter === LEGACY_ELIMINATE_FILTER ? true : initialEliminateDuplicates;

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
            filter: normalizedInitial.filter,
            limit,
            region,
            eliminateDuplicates: initialEliminate,
            onlyJoinable: normalizedInitial.onlyJoinable,

            getQueryParams() {
                return {
                    filter: this.filter,
                    limit: this.limit,
                    region: this.region,
                    eliminate_duplicates: String(this.eliminateDuplicates).toLowerCase(),
                    only_joinable: String(this.onlyJoinable).toLowerCase(),
                };
            },

            buildFragmentUrl() {
                return `${fragmentBaseUrl}?${buildQueryString(this.getQueryParams())}`;
            },

            buildShellUrl() {
                return `${window.location.pathname}?${buildQueryString(this.getQueryParams())}`;
            },

            syncShellUi() {
                const eliminateInput = document.getElementById('eliminateDuplicatesInput');
                const onlyJoinableInput = document.getElementById('onlyJoinableInput');
                const onlyJoinableCheckbox = document.getElementById('onlyJoinableCheckbox');
                filterControl?.refresh();
                if (eliminateInput) eliminateInput.value = String(this.eliminateDuplicates).toLowerCase();
                if (onlyJoinableInput) onlyJoinableInput.value = String(this.onlyJoinable);
                if (onlyJoinableCheckbox) onlyJoinableCheckbox.checked = this.onlyJoinable;
            },

            applyStateFromUrl() {
                const state = parseBoardStateFromParams(
                    new URLSearchParams(window.location.search),
                    {
                        filter: initialFilter,
                        eliminateDuplicates: initialEliminateDuplicates,
                        onlyJoinable: initialOnlyJoinable,
                    },
                );
                this.filter = state.filter;
                this.eliminateDuplicates = state.eliminateDuplicates;
                this.onlyJoinable = state.onlyJoinable;
            },

            persistPrefs() {
                writeStoredPrefs(boardType, this);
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
                    startAgoUpdater(container);
                    this.syncShellUi();
                    window.BoardShell?.afterRender(container, { soft, prev });

                    if (updateHistory) {
                        history.pushState({ [stateKey]: this.getQueryParams() }, '', this.buildShellUrl());
                    }
                } catch (error) {
                    if (error.name === 'AbortError') return;
                    // 更新に失敗したときは、今の一覧を残してお知らせだけ出す
                    if (soft && window.BoardShell) {
                        window.BoardShell.softError();
                        return;
                    }
                    console.error('Recruitment board fragment load error:', error);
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

            // フィルターのポップアップから（変えたものだけを渡す）
            setFilters(next) {
                const filter = next.filter ?? this.filter;
                const eliminateDuplicates = next.eliminateDuplicates ?? this.eliminateDuplicates;
                if (filter === this.filter && eliminateDuplicates === this.eliminateDuplicates) return Promise.resolve();
                this.filter = filter;
                this.eliminateDuplicates = eliminateDuplicates;
                filterControl?.refresh();
                return this.load({ updateHistory: true });
            },

            setOnlyJoinable(enabled) {
                const next = Boolean(enabled);
                if (next === this.onlyJoinable) return Promise.resolve();
                this.onlyJoinable = next;
                return this.load({ updateHistory: true });
            },

            navigateAfterPost() {
                return this.load({ updateHistory: false });
            },

            init() {
                if (!window.recruitmentBoardFragments) {
                    window.recruitmentBoardFragments = {};
                }
                window.recruitmentBoardFragments[boardType] = this;
                window.BoardShell?.attach(this);

                const params = new URLSearchParams(window.location.search);
                if (!params.has('filter') && !params.has('eliminate_duplicates')) {
                    let storedFilter = null;
                    try {
                        storedFilter = localStorage.getItem(STORAGE_KEY_FILTER[boardType]);
                    } catch {
                        /* ignore */
                    }
                    const storedEliminate = readStoredBool(STORAGE_KEY_ELIMINATE[boardType]);
                    if (storedFilter === 'only_can_participate') {
                        this.filter = 'all';
                        if (!params.has('only_joinable')) this.onlyJoinable = true;
                    } else if (storedFilter === LEGACY_ELIMINATE_FILTER) {
                        // 旧: 「連投を排除して表示」が1つの値だった
                        this.filter = 'all';
                        this.eliminateDuplicates = true;
                    } else {
                        const validStored = readStoredPref(STORAGE_KEY_FILTER[boardType], VALID_FILTERS);
                        if (validStored) {
                            this.filter = validStored;
                            // 旧の保存（連投の排除の保存がない）では、「連投を排除して表示」以外の値は連投を含んでいた
                            if (storedEliminate === null) this.eliminateDuplicates = false;
                        }
                    }
                    if (storedEliminate !== null) this.eliminateDuplicates = storedEliminate;
                }
                if (!params.has('only_joinable') && params.get('filter') !== 'only_can_participate') {
                    const storedJoinable = readStoredBool(STORAGE_KEY_ONLY_JOINABLE[boardType]);
                    if (storedJoinable !== null) this.onlyJoinable = storedJoinable;
                }

                this.persistPrefs();
                this.syncShellUi();
                history.replaceState({ [stateKey]: this.getQueryParams() }, '', this.buildShellUrl());
                return this.load({ updateHistory: false }).then(() => {
                    return window.BoardFragmentPagination?.restoreAfterChat?.(this);
                });
            },
        };

        if (window.BoardFragmentPagination) {
            return window.BoardFragmentPagination.enhanceBoardFragmentLoader(loader, {
                fragmentBaseUrl,
                lang,
                updatePostAgoTexts,
                getContentRoot: () => document.querySelector(`#${boardType}-board-posts-root [x-ref="content"]`),
            });
        }
        return loader;
    };

    function bindPostActionDelegation(config) {
        const { boardType, postsRootId, lang, blockUserUrl } = config;
        if (postDelegationBound[boardType]) return;

        const root = document.getElementById(postsRootId);
        if (!root) return;

        postDelegationBound[boardType] = true;

        root.addEventListener('click', async (event) => {
            const deleteBtn = event.target.closest('.post-card__delete-button');
            if (deleteBtn) {
                const postId = deleteBtn.dataset.postId;
                const msg = lang === 'ja'
                    ? 'この投稿を削除しますか？\nこの操作は取り消せません。'
                    : 'Are you sure you want to delete this post?\nThis action cannot be undone.';
                if (!confirm(msg)) return;
                try {
                    const response = await fetch(`/${lang}/boards/posts/${postId}`, { method: 'DELETE' });
                    if (response.ok) await reloadPostsFromFragment(boardType);
                    else {
                        const errorData = await response.json().catch(() => ({}));
                        alert(lang === 'ja'
                            ? `削除に失敗しました: ${errorData.detail || ''}`
                            : `Failed to delete: ${errorData.detail || ''}`);
                    }
                } catch {
                    alert(lang === 'ja' ? '削除中にエラーが発生しました。' : 'An error occurred while deleting.');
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
                    ? 'この投稿者を本当にブロックしますか？'
                    : 'Are you sure you want to block this poster?';
                if (!confirm(msg)) return;
                try {
                    const response = await fetch(blockUserUrl, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            blocked_user_id: blockBtn.dataset.blockedUserId
                                ? parseInt(blockBtn.dataset.blockedUserId, 10)
                                : null,
                            blocked_anonymous_id: blockBtn.dataset.blockedAnonymousId || null,
                            source_post_id: blockBtn.dataset.sourcePostId
                                ? parseInt(blockBtn.dataset.sourcePostId, 10)
                                : null,
                        }),
                    });
                    if (response.ok) {
                        await reloadPostsFromFragment(boardType);
                    } else {
                        const errorData = await response.json().catch(() => ({}));
                        if (errorData.success === false) {
                            alert(lang === 'ja'
                                ? 'このユーザーはすでにブロックされています。'
                                : 'This user is already blocked.');
                            await reloadPostsFromFragment(boardType);
                        } else {
                            alert(lang === 'ja' ? 'ユーザーのブロックに失敗しました。' : 'Failed to block user.');
                        }
                    }
                } catch {
                    alert(lang === 'ja' ? 'ユーザーのブロックに失敗しました。' : 'Failed to block user.');
                }
            }
        });
    }

    // フィルターのボタン: 表示する投稿（1つ選ぶ）と、連投を排除して表示（スイッチ。はじめはオン）
    function bindFilterControl(boardType, lang) {
        const F = window.BIBoardFilter;
        const button = document.getElementById('boardFilterButton');
        if (!F || !button || filterControl) return;
        const ja = lang === 'ja';
        const SCOPES = [['all', 'すべての投稿', 'All posts'], ['only_participated_threads', 'チャットに参加した投稿', 'Chats you joined'], ['only_own_posts', '自分の投稿', 'Your posts']];
        const loader = () => getFragment(boardType) || { filter: 'all', eliminateDuplicates: true };
        const isDefault = () => { const l = loader(); return l.filter === 'all' && Boolean(l.eliminateDuplicates); };
        filterControl = F.attach(button, {
            label: () => {
                const l = loader();
                const parts = [];
                if (l.filter !== 'all') { const x = SCOPES.find((r) => r[0] === l.filter); if (x) parts.push(ja ? x[1] : x[2]); }
                if (!l.eliminateDuplicates) parts.push(ja ? '連投を含む' : 'With duplicates');
                return parts.length ? parts.join(ja ? '・' : ', ') : (ja ? 'すべて表示' : 'Show All');
            },
            state: () => (isDefault() ? '' : 'on'),
            build(pop) {
                const l = loader();
                const scope = F.section(pop, ja ? '表示する投稿' : 'Posts');
                SCOPES.forEach(([value, nameJa, nameEn]) => F.option(scope, {
                    label: ja ? nameJa : nameEn, on: l.filter === value, onClick: () => getFragment(boardType)?.setFilters({ filter: value }),
                }));
                F.switchRow(F.section(pop), {
                    label: ja ? '連投を排除して表示' : 'Hide duplicate posts',
                    sub: ja ? '同じ人の投稿は最新のみ表示' : 'Show only the latest post per person',
                    on: Boolean(l.eliminateDuplicates),
                    onClick: () => getFragment(boardType)?.setFilters({ eliminateDuplicates: !l.eliminateDuplicates }),
                });
                if (!isDefault()) {
                    F.reset(pop, ja ? 'リセット' : 'Reset', () => getFragment(boardType)?.setFilters({ filter: 'all', eliminateDuplicates: true }));
                }
            },
        });
    }

    function bindShellControls(config) {
        const {
            boardType,
            stateKey,
            lang,
            checkPostPermissionUrl,
            openPostModalEvent,
            postRestrictedEvent,
        } = config;

        const filterForm = document.getElementById('filterForm');
        bindFilterControl(boardType, lang);
        if (filterForm) {
            filterForm.addEventListener('submit', (event) => {
                event.preventDefault();
            });
        }

        const onlyJoinableCheckbox = document.getElementById('onlyJoinableCheckbox');
        if (onlyJoinableCheckbox) {
            onlyJoinableCheckbox.addEventListener('change', () => {
                const fragment = getFragment(boardType);
                if (fragment) fragment.setOnlyJoinable(onlyJoinableCheckbox.checked);
            });
        }

        // 更新ボタン・引っ張って更新は board_shell.js（一覧を残したまま reloadPosts で取り直す）

        window.addEventListener('popstate', (event) => {
            // モーダルを戻る操作で閉じた場合は一覧を読み込み直さない
            if (window.BrawlInsightsModalBack?.consumePopState(event)) return;
            const fragment = getFragment(boardType);
            if (!fragment) return;

            if (event.state?.[stateKey]) {
                const state = event.state[stateKey];
                const normalized = normalizeRecruitmentFilter(
                    state.filter || 'all',
                    state.only_joinable === 'true' || state.only_joinable === true,
                );
                fragment.filter = normalized.filter;
                fragment.onlyJoinable = normalized.onlyJoinable;
                fragment.eliminateDuplicates = state.eliminate_duplicates === 'true'
                    || state.eliminate_duplicates === true
                    || state.filter === LEGACY_ELIMINATE_FILTER;
            } else {
                fragment.applyStateFromUrl();
            }
            fragment.load({ updateHistory: false });
        });

        const fab = document.getElementById('fab');
        if (fab) {
            const cooldown = parseInt(fab.dataset.cooldown, 10);
            if (cooldown > 0) scheduleFabCooldownRelease(boardType, fab, cooldown);

            if (!fab.classList.contains('fab--grayed-out')) {
                fab.addEventListener('click', async () => {
                    try {
                        const response = await fetch(checkPostPermissionUrl);
                        const data = await response.json();
                        if (data.is_permitted) {
                            document.dispatchEvent(new CustomEvent(openPostModalEvent));
                        } else if (data.cooldown > 0) {
                            const minutes = Math.floor(data.cooldown / 60);
                            const seconds = data.cooldown % 60;
                            const alertMessage = minutes > 0
                                ? (lang === 'ja'
                                    ? `現在クールタイム中です。次の投稿まであと${minutes}分${seconds}秒お待ちください。`
                                    : `Please wait ${minutes}m ${seconds}s for the next post.`)
                                : (lang === 'ja'
                                    ? `現在クールタイム中です。次の投稿まであと${seconds}秒お待ちください。`
                                    : `Please wait ${seconds}s for the next post.`);
                            alert(alertMessage);
                        } else {
                            document.dispatchEvent(new CustomEvent(postRestrictedEvent));
                        }
                    } catch {
                        alert(lang === 'ja' ? 'エラーが発生しました。時間をおいて再試行してください。' : 'An error occurred. Please try again later.');
                    }
                });
            }
        }
    }

    window.initRecruitmentBoardShell = function initRecruitmentBoardShell(config) {
        bindPostActionDelegation(config);
        bindShellControls(config);
    };

    window.scheduleRecruitmentBoardFabCooldown = function scheduleRecruitmentBoardFabCooldown(boardType, fab, seconds) {
        scheduleFabCooldownRelease(boardType, fab, seconds);
    };

    window.navigateRecruitmentBoardAfterPost = function navigateRecruitmentBoardAfterPost(boardType) {
        const fragment = getFragment(boardType);
        if (fragment) return fragment.navigateAfterPost();
        return Promise.resolve();
    };

    window.fetchRecruitmentBoardCooldown = async function fetchRecruitmentBoardCooldown(checkPostPermissionUrl) {
        try {
            const response = await fetch(checkPostPermissionUrl);
            const data = await response.json();
            return data.cooldown > 0 ? data.cooldown : 0;
        } catch {
            return 0;
        }
    };
})();
