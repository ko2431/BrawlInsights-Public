/**
 * チーム募集掲示板 Shell + Fragment 制御（Phase 2）
 */
(function () {
    'use strict';

    const AGO_UPDATE_INTERVAL_MS = 60000;
    const STORAGE_KEY_CATEGORY = 'teamBoardCategory';
    const STORAGE_KEY_FILTER = 'teamBoardFilter';
    const STORAGE_KEY_ONLY_JOINABLE = 'teamBoardOnlyJoinable';
    const STORAGE_KEY_RECRUIT = 'teamBoardRecruit';
    const STORAGE_KEY_ELIMINATE = 'teamBoardEliminateDuplicates';
    const VALID_CATEGORIES = new Set(['all', 'trophy', 'ranked', 'friendly', 'event']);
    // フィルター（B-119 段階4）: 募集の種類（recruit）・表示する投稿（filter）・連投を排除（eliminateDuplicates）を別々に選ぶ
    const VALID_FILTERS = new Set(['all', 'only_participated_threads', 'only_own_posts']);
    const VALID_RECRUITS = new Set(['all', 'instant', 'later']);

    let fabCooldownTimer = null;
    let postDelegationBound = false;
    let filterControl = null; // フィルターのボタン（BIBoardFilter.attach）

    // フィルターのボタン: 募集の種類・表示する投稿（1つずつ選ぶ）と、連投を排除して表示（スイッチ。はじめはオフ）
    function bindFilterControl(lang) {
        const F = window.BIBoardFilter;
        const button = document.getElementById('boardFilterButton');
        if (!F || !button || filterControl) return;
        const ja = lang === 'ja';
        const RECRUITS = [['all', 'すべての募集', 'All recruits'], ['instant', '今すぐ募集', 'Instant'], ['later', '後から募集', 'Later']];
        const SCOPES = [['all', 'すべての投稿', 'All posts'], ['only_participated_threads', 'チャットに参加した投稿', 'Chats you joined'], ['only_own_posts', '自分の投稿', 'Your posts']];
        const loader = () => window.teamBoardFragment || { recruit: 'all', filter: 'all', eliminateDuplicates: false };
        const isDefault = () => { const l = loader(); return l.recruit === 'all' && l.filter === 'all' && !l.eliminateDuplicates; };
        const text = (list, value) => { const x = list.find((r) => r[0] === value); return x ? (ja ? x[1] : x[2]) : ''; };
        filterControl = F.attach(button, {
            label: () => {
                const l = loader();
                const parts = [];
                if (l.recruit !== 'all') parts.push(text(RECRUITS, l.recruit));
                if (l.filter !== 'all') parts.push(text(SCOPES, l.filter));
                if (l.eliminateDuplicates) parts.push(ja ? '連投を排除' : 'No duplicates');
                return parts.length ? parts.join(ja ? '・' : ', ') : (ja ? 'すべて表示' : 'Show All');
            },
            state: () => (isDefault() ? '' : 'on'),
            build(pop) {
                const l = loader();
                const kind = F.section(pop, ja ? '募集の種類' : 'Recruit type');
                RECRUITS.forEach(([value, nameJa, nameEn]) => F.option(kind, {
                    label: ja ? nameJa : nameEn, on: l.recruit === value, onClick: () => window.teamBoardFragment?.setFilters({ recruit: value }),
                }));
                const scope = F.section(pop, ja ? '表示する投稿' : 'Posts');
                SCOPES.forEach(([value, nameJa, nameEn]) => F.option(scope, {
                    label: ja ? nameJa : nameEn, on: l.filter === value, onClick: () => window.teamBoardFragment?.setFilters({ filter: value }),
                }));
                F.switchRow(F.section(pop), {
                    label: ja ? '連投を排除して表示' : 'Hide duplicate posts',
                    sub: ja ? '同じ人の投稿は最新のみ表示' : 'Show only the latest post per person',
                    on: Boolean(l.eliminateDuplicates),
                    onClick: () => window.teamBoardFragment?.setFilters({ eliminateDuplicates: !l.eliminateDuplicates }),
                });
                if (!isDefault()) {
                    F.reset(pop, ja ? 'リセット' : 'Reset', () => window.teamBoardFragment?.setFilters({ recruit: 'all', filter: 'all', eliminateDuplicates: false }));
                }
            },
        });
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

    function writeStoredPrefs(loader) {
        try {
            if (VALID_CATEGORIES.has(loader.category)) localStorage.setItem(STORAGE_KEY_CATEGORY, loader.category);
            if (VALID_FILTERS.has(loader.filter)) localStorage.setItem(STORAGE_KEY_FILTER, loader.filter);
            if (VALID_RECRUITS.has(loader.recruit)) localStorage.setItem(STORAGE_KEY_RECRUIT, loader.recruit);
            localStorage.setItem(STORAGE_KEY_ONLY_JOINABLE, String(Boolean(loader.onlyJoinable)));
            localStorage.setItem(STORAGE_KEY_ELIMINATE, String(Boolean(loader.eliminateDuplicates)));
        } catch {
            /* ignore */
        }
    }

    // 旧フィルターの値（参加可能のみ・今すぐ／後から募集のみ）を読み替える（サーバーの _normalize_team_board_filter と同じ）
    function normalizeTeamFilter(filter, onlyJoinable, recruit = 'all') {
        let next = { filter, onlyJoinable: Boolean(onlyJoinable), recruit: VALID_RECRUITS.has(recruit) ? recruit : 'all' };
        if (filter === 'only_can_participate') next = { ...next, filter: 'all', onlyJoinable: true };
        else if (filter === 'only_instant_recruitment') next = { ...next, filter: 'all', recruit: 'instant' };
        else if (filter === 'only_later_recruitment') next = { ...next, filter: 'all', recruit: 'later' };
        if (!VALID_FILTERS.has(next.filter)) next.filter = 'all';
        return next;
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

    function parseCreatedAtMs(createdAt) {
        if (!createdAt) return null;
        // '2025-01-01 23:59:00Z' → Date.parse 可能な ISO 形式へ
        const normalized = createdAt.includes('T')
            ? createdAt
            : createdAt.replace(' ', 'T');
        const ms = Date.parse(normalized);
        return Number.isNaN(ms) ? null : ms;
    }

    function getCloseCooldownRemainingSeconds(btn) {
        const createdMs = parseCreatedAtMs(btn.dataset.createdAt);
        if (createdMs == null) return 0;
        const cooldownSeconds = parseInt(btn.dataset.closeCooldownSeconds || '120', 10);
        const elapsed = (Date.now() - createdMs) / 1000;
        return Math.max(0, Math.ceil(cooldownSeconds - elapsed));
    }

    function syncCloseButtonCooldownState(btn) {
        if (!btn || !btn.classList.contains('post-card__close-button')) return;
        const remaining = getCloseCooldownRemainingSeconds(btn);
        if (remaining > 0) {
            btn.classList.add('disabled');
            if (!btn._closeCooldownTimer) {
                btn._closeCooldownTimer = setTimeout(() => {
                    btn._closeCooldownTimer = null;
                    syncCloseButtonCooldownState(btn);
                }, remaining * 1000);
            }
        } else {
            btn.classList.remove('disabled');
            if (btn._closeCooldownTimer) {
                clearTimeout(btn._closeCooldownTimer);
                btn._closeCooldownTimer = null;
            }
        }
    }

    function scheduleCloseButtonCooldowns(root) {
        if (!root) return;
        root.querySelectorAll('.post-card__close-button[data-created-at]').forEach((btn) => {
            syncCloseButtonCooldownState(btn);
        });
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
        if (window.teamBoardFragment) {
            return window.teamBoardFragment.reloadPosts();
        }
        return Promise.resolve();
    }

    window.teamBoardFragmentLoader = function teamBoardFragmentLoader(config) {
        const {
            fragmentBaseUrl,
            lang,
            category: initialCategory,
            mode: initialMode,
            filter: initialFilter,
            recruit: initialRecruit,
            limit,
            region,
            eliminateDuplicates,
            onlyJoinable: initialOnlyJoinable,
        } = config;

        const normalizedInitial = normalizeTeamFilter(initialFilter || 'all', Boolean(initialOnlyJoinable), initialRecruit || 'all');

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
            scheduleCloseButtonCooldowns(container);
            agoIntervalId = setInterval(() => updatePostAgoTexts(container, lang), AGO_UPDATE_INTERVAL_MS);
        };

        const loader = {
            isLoading: true,
            hasError: false,
            category: initialCategory,
            mode: initialMode,
            filter: normalizedInitial.filter,
            recruit: normalizedInitial.recruit,
            limit,
            region,
            eliminateDuplicates,
            onlyJoinable: normalizedInitial.onlyJoinable,

            getQueryParams() {
                return {
                    category: this.category,
                    mode: this.mode,
                    filter: this.filter,
                    recruit: this.recruit,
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
                document.querySelectorAll('[data-board-tab]').forEach((link) => {
                    link.classList.toggle('is-active', link.dataset.boardTab === this.category);
                });

                const filterSelect = document.getElementById('filterSelect');
                const categoryInput = document.querySelector('#filterForm input[name="category"]');
                const modeInput = document.querySelector('#filterForm input[name="mode"]');
                const onlyJoinableInput = document.getElementById('onlyJoinableInput');
                const onlyJoinableCheckbox = document.getElementById('onlyJoinableCheckbox');
                if (filterSelect) filterSelect.value = this.filter;
                if (categoryInput) categoryInput.value = this.category;
                if (modeInput) modeInput.value = this.mode;
                if (onlyJoinableInput) onlyJoinableInput.value = String(this.onlyJoinable);
                if (onlyJoinableCheckbox) onlyJoinableCheckbox.checked = this.onlyJoinable;
                filterControl?.refresh();
            },

            applyStateFromUrl() {
                const params = new URLSearchParams(window.location.search);
                this.category = params.get('category') || initialCategory || 'all';
                this.mode = params.get('mode') || initialMode || 'all';
                const oj = params.get('only_joinable');
                let onlyJoinable = oj === 'true' || oj === '1';
                const normalized = normalizeTeamFilter(params.get('filter') || initialFilter || 'all', onlyJoinable, params.get('recruit') || initialRecruit || 'all');
                this.filter = normalized.filter;
                this.recruit = normalized.recruit;
                this.onlyJoinable = normalized.onlyJoinable;
                const ed = params.get('eliminate_duplicates');
                if (ed !== null) {
                    this.eliminateDuplicates = ed === 'true' || ed === '1';
                }
            },

            persistPrefs() {
                writeStoredPrefs(this);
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
                        history.pushState({ teamBoard: this.getQueryParams() }, '', this.buildShellUrl());
                    }
                } catch (error) {
                    if (error.name === 'AbortError') return;
                    // 更新に失敗したときは、今の一覧を残してお知らせだけ出す
                    if (soft && window.BoardShell) {
                        window.BoardShell.softError();
                        return;
                    }
                    console.error('Team board fragment load error:', error);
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

            setCategory(newCategory) {
                if (newCategory === this.category) {
                    return this.reloadPosts();
                }
                this.category = newCategory;
                return this.load({ updateHistory: true });
            },

            // フィルターのポップアップから（変えたものだけを渡す）
            setFilters(next) {
                const merged = {
                    filter: next.filter ?? this.filter,
                    recruit: next.recruit ?? this.recruit,
                    eliminateDuplicates: next.eliminateDuplicates ?? this.eliminateDuplicates,
                };
                if (merged.filter === this.filter && merged.recruit === this.recruit && merged.eliminateDuplicates === this.eliminateDuplicates) {
                    return Promise.resolve();
                }
                Object.assign(this, merged);
                filterControl?.refresh();
                return this.load({ updateHistory: true });
            },

            setOnlyJoinable(enabled) {
                const next = Boolean(enabled);
                if (next === this.onlyJoinable) return Promise.resolve();
                this.onlyJoinable = next;
                return this.load({ updateHistory: true });
            },

            navigateAfterPost(postedCategory) {
                if (this.category !== 'all' && this.category !== postedCategory) {
                    this.category = 'all';
                }
                return this.load({ updateHistory: true });
            },

            init() {
                window.teamBoardFragment = this;
                window.BoardShell?.attach(this);

                const params = new URLSearchParams(window.location.search);
                if (!params.has('category')) {
                    const storedCategory = readStoredPref(STORAGE_KEY_CATEGORY, VALID_CATEGORIES);
                    if (storedCategory) this.category = storedCategory;
                }
                if (!params.has('filter') && !params.has('recruit')) {
                    let storedFilter = null;
                    try {
                        storedFilter = localStorage.getItem(STORAGE_KEY_FILTER);
                    } catch {
                        /* ignore */
                    }
                    if (storedFilter) {
                        // 旧: 1つの値だった保存（今すぐ／後から募集のみ・参加可能のみ）も読み替える
                        const stored = normalizeTeamFilter(storedFilter, this.onlyJoinable, readStoredPref(STORAGE_KEY_RECRUIT, VALID_RECRUITS) || 'all');
                        this.filter = stored.filter;
                        this.recruit = stored.recruit;
                        if (stored.onlyJoinable && !params.has('only_joinable')) this.onlyJoinable = true;
                    }
                }
                if (!params.has('eliminate_duplicates')) {
                    const storedEliminate = readStoredBool(STORAGE_KEY_ELIMINATE);
                    if (storedEliminate !== null) this.eliminateDuplicates = storedEliminate;
                }
                if (!params.has('only_joinable') && params.get('filter') !== 'only_can_participate') {
                    const storedJoinable = readStoredBool(STORAGE_KEY_ONLY_JOINABLE);
                    if (storedJoinable !== null) this.onlyJoinable = storedJoinable;
                }

                this.persistPrefs();
                this.syncShellUi();
                history.replaceState({ teamBoard: this.getQueryParams() }, '', this.buildShellUrl());
                return this.load({ updateHistory: false }).then(() => {
                    return window.BoardFragmentPagination?.restoreAfterChat?.(this);
                });
            },
        };

        if (window.BoardFragmentPagination) {
            return window.BoardFragmentPagination.enhanceBoardFragmentLoader(loader, {
                fragmentBaseUrl,
                lang,
                updatePostAgoTexts: (root, langArg) => {
                    updatePostAgoTexts(root, langArg);
                    scheduleCloseButtonCooldowns(root);
                },
                getContentRoot: () => document.querySelector('#team-board-posts-root [x-ref="content"]'),
            });
        }
        return loader;
    };

    function bindPostActionDelegation(config) {
        if (postDelegationBound) return;
        const root = document.getElementById('team-board-posts-root');
        if (!root) return;

        const { lang, blockUserUrl } = config;
        postDelegationBound = true;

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

            const closeBtn = event.target.closest('.post-card__close-button');
            if (closeBtn) {
                const remaining = getCloseCooldownRemainingSeconds(closeBtn);
                if (remaining > 0) {
                    window.biNotice(lang === 'ja'
                        ? '投稿直後は募集を終了できません\nしばらくお待ちください'
                        : "You can't close a post right after posting\nPlease wait a moment", 'info');
                    return;
                }
                const postId = closeBtn.dataset.postId;
                const msg = lang === 'ja'
                    ? 'この募集を終了しますか？'
                    : 'End this recruitment?';
                if (!confirm(msg)) return;
                try {
                    const response = await fetch(`/${lang}/boards/posts/${postId}/close`, { method: 'POST' });
                    if (response.ok) {
                        window.biNotice(lang === 'ja' ? '募集を終了しました' : 'Recruitment closed');
                        await reloadPostsFromFragment();
                    } else {
                        const errorData = await response.json().catch(() => ({}));
                        window.biNotice.fail(lang === 'ja' ? '募集を終了できませんでした' : "Couldn't close the recruitment", errorData.detail);
                    }
                } catch {
                    window.biNotice.net();
                }
                return;
            }

            const reopenBtn = event.target.closest('.post-card__reopen-button');
            if (reopenBtn) {
                const postId = reopenBtn.dataset.postId;
                const msg = lang === 'ja'
                    ? 'この募集を再開しますか？'
                    : 'Reopen this recruitment?';
                if (!confirm(msg)) return;
                try {
                    const response = await fetch(`/${lang}/boards/posts/${postId}/reopen`, { method: 'POST' });
                    if (response.ok) {
                        window.biNotice(lang === 'ja' ? '募集を再開しました' : 'Recruitment reopened');
                        await reloadPostsFromFragment();
                    } else {
                        const errorData = await response.json().catch(() => ({}));
                        window.biNotice.fail(lang === 'ja' ? '募集を再開できませんでした' : "Couldn't reopen the recruitment", errorData.detail);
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
                        window.biNotice(lang === 'ja' ? '投稿者をブロックしました' : 'Blocked the poster');
                        await reloadPostsFromFragment();
                    } else {
                        const errorData = await response.json().catch(() => ({}));
                        if (errorData.success === false) {
                            window.biNotice(lang === 'ja' ? 'このユーザーはすでにブロック済みです' : "You've already blocked this user", 'info');
                            await reloadPostsFromFragment();
                        } else {
                            window.biNotice.fail(lang === 'ja' ? 'ブロックできませんでした' : "Couldn't block");
                        }
                    }
                } catch {
                    window.biNotice.net();
                }
            }
        });
    }

    function bindShellControls(config) {
        const { checkPostPermissionUrl, lang } = config;

        document.querySelectorAll('[data-board-tab]').forEach((link) => {
            link.addEventListener('click', (event) => {
                event.preventDefault();
                const category = link.dataset.boardTab;
                if (window.teamBoardFragment && category) {
                    window.teamBoardFragment.setCategory(category);
                }
            });
        });

        const filterForm = document.getElementById('filterForm');
        bindFilterControl(config.lang);
        if (filterForm) {
            filterForm.addEventListener('submit', (event) => {
                event.preventDefault();
            });
        }

        const onlyJoinableCheckbox = document.getElementById('onlyJoinableCheckbox');
        if (onlyJoinableCheckbox) {
            onlyJoinableCheckbox.addEventListener('change', () => {
                if (window.teamBoardFragment) {
                    window.teamBoardFragment.setOnlyJoinable(onlyJoinableCheckbox.checked);
                }
            });
        }

        // 更新ボタン・引っ張って更新は board_shell.js（一覧を残したまま reloadPosts で取り直す）

        window.addEventListener('popstate', (event) => {
            // モーダルを戻る操作で閉じた場合は一覧を読み込み直さない
            if (window.BrawlInsightsModalBack?.consumePopState(event)) return;
            if (!window.teamBoardFragment) return;
            if (event.state?.teamBoard) {
                const state = event.state.teamBoard;
                window.teamBoardFragment.category = state.category || 'all';
                window.teamBoardFragment.mode = state.mode || 'all';
                const normalized = normalizeTeamFilter(
                    state.filter || 'all',
                    state.only_joinable === 'true' || state.only_joinable === true,
                    state.recruit || 'all',
                );
                window.teamBoardFragment.filter = normalized.filter;
                window.teamBoardFragment.recruit = normalized.recruit;
                window.teamBoardFragment.onlyJoinable = normalized.onlyJoinable;
                window.teamBoardFragment.eliminateDuplicates = state.eliminate_duplicates === 'true'
                    || state.eliminate_duplicates === true;
            } else {
                window.teamBoardFragment.applyStateFromUrl();
            }
            window.teamBoardFragment.load({ updateHistory: false });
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
                            document.dispatchEvent(new CustomEvent('team-board:open-post-modal'));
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
                            document.dispatchEvent(new CustomEvent('team-board:post-restricted'));
                        }
                    } catch {
                        alert(lang === 'ja' ? 'エラーが発生しました。時間をおいて再試行してください。' : 'An error occurred. Please try again later.');
                    }
                });
            }
        }
    }

    window.initTeamBoardShell = function initTeamBoardShell(config) {
        bindPostActionDelegation(config);
        bindShellControls(config);
    };

    window.scheduleTeamBoardFabCooldown = scheduleFabCooldownRelease;

    window.navigateTeamBoardAfterPost = function navigateTeamBoardAfterPost(postedCategory) {
        if (window.teamBoardFragment) {
            return window.teamBoardFragment.navigateAfterPost(postedCategory);
        }
        return Promise.resolve();
    };

    window.fetchTeamBoardCooldown = async function fetchTeamBoardCooldown(checkPostPermissionUrl) {
        try {
            const response = await fetch(checkPostPermissionUrl);
            const data = await response.json();
            return data.cooldown > 0 ? data.cooldown : 0;
        } catch {
            return 0;
        }
    };
})();
