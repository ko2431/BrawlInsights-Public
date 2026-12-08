/**
 * 通知画面 Shell + Fragment 制御
 */
(function () {
    'use strict';

    const AGO_UPDATE_INTERVAL_MS = 60000;
    const VALID_FILTERS = new Set([
        'all',
        'post_like',
        'own_post_message',
        'participated_thread_message',
        'subscribed_thread_message',
        'message_mention',
        'message_reply',
        'message_reaction',
        'token_gift',
    ]);
    const ITEMS_CONTAINER_SELECTOR = '.notifications__container';

    let userMenuDelegationBound = false;

    function parseUtcDatetime(str) {
        if (!str) return null;
        const normalized = str.includes('T') ? str : str.replace(' ', 'T');
        const date = new Date(normalized);
        return Number.isNaN(date.getTime()) ? null : date;
    }

    function formatNotificationAgoText(createdAt, lang) {
        const created = typeof createdAt === 'string' ? parseUtcDatetime(createdAt) : createdAt;
        if (!created) return '';

        const seconds = Math.floor((Date.now() - created.getTime()) / 1000);
        if (seconds < 60) return lang === 'ja' ? 'たった今' : 'Just Now';
        const minutes = Math.floor(seconds / 60);
        if (minutes < 60) return lang === 'ja' ? `${minutes}分` : `${minutes}m`;
        const hours = Math.floor(minutes / 60);
        if (hours < 24) return lang === 'ja' ? `${hours}時間` : `${hours}h`;
        const days = Math.floor(hours / 24);
        return lang === 'ja' ? `${days}日` : `${days}d`;
    }

    function updateNotificationAgoTexts(root, lang) {
        if (!root) return;
        root.querySelectorAll('.notification-title__text--ago[data-created-at]').forEach((el) => {
            const text = formatNotificationAgoText(el.dataset.createdAt, lang);
            if (!text) return;
            // 変わった数字だけ入れ替える（board_shell.js）
            if (window.BoardShell) window.BoardShell.setAgo(el, `・${text}`);
            else el.textContent = `・${text}`;
        });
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

    window.notificationsFragmentLoader = function notificationsFragmentLoader(config) {
        const {
            fragmentBaseUrl,
            lang,
            filter: initialFilter,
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
            updateNotificationAgoTexts(container, lang);
            agoIntervalId = setInterval(
                () => updateNotificationAgoTexts(container, lang),
                AGO_UPDATE_INTERVAL_MS,
            );
        };

        const loader = {
            isLoading: true,
            hasError: false,
            filter: VALID_FILTERS.has(initialFilter) ? initialFilter : 'all',

            getQueryParams() {
                return { filter: this.filter };
            },

            buildFragmentUrl() {
                return `${fragmentBaseUrl}?${buildQueryString(this.getQueryParams())}`;
            },

            buildShellUrl() {
                return `${window.location.pathname}?${buildQueryString(this.getQueryParams())}`;
            },

            syncShellUi() {
                const filterSelect = document.getElementById('filterSelect');
                if (filterSelect) filterSelect.value = this.filter;
                notificationFilterControl?.refresh();
            },

            applyStateFromUrl() {
                const params = new URLSearchParams(window.location.search);
                const nextFilter = params.get('filter') || initialFilter || 'all';
                this.filter = VALID_FILTERS.has(nextFilter) ? nextFilter : 'all';
            },

            // soft: 一覧を残したまま取り直す（更新ボタン・引っ張って更新など）。仮の行は出さない
            async load({ updateHistory = false, soft = false } = {}) {
                if (abortController) abortController.abort();
                abortController = new AbortController();
                const signal = abortController.signal;
                const currentLoadId = ++loadId;

                window.BoardShell?.beforeLoad({ soft });
                this.isLoading = !soft;
                this.hasError = false;
                this.syncShellUi();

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
                    window.BoardShell?.afterRender(container, { soft, prev });

                    if (updateHistory) {
                        history.pushState({ notificationsBoard: this.getQueryParams() }, '', this.buildShellUrl());
                    }
                } catch (error) {
                    if (error.name === 'AbortError') return;
                    console.error('Notifications fragment load error:', error);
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

            setFilter(newFilter) {
                const nextFilter = VALID_FILTERS.has(newFilter) ? newFilter : 'all';
                if (nextFilter === this.filter) return Promise.resolve();
                this.filter = nextFilter;
                return this.load({ updateHistory: true });
            },

            init() {
                window.notificationsFragment = this;
                window.BoardShell?.attach(this);
                this.applyStateFromUrl();
                this.syncShellUi();
                history.replaceState({ notificationsBoard: this.getQueryParams() }, '', this.buildShellUrl());
                return this.load({ updateHistory: false }).then(() => {
                    return window.BoardFragmentPagination?.restoreAfterChat?.(this);
                });
            },
        };

        if (window.BoardFragmentPagination) {
            return window.BoardFragmentPagination.enhanceBoardFragmentLoader(loader, {
                fragmentBaseUrl,
                lang,
                updatePostAgoTexts: updateNotificationAgoTexts,
                getContentRoot: () => document.querySelector('#notifications-root [x-ref="content"]'),
                itemsContainerSelector: ITEMS_CONTAINER_SELECTOR,
                loadMoreErrorJa: '通知を読み込めませんでした\n通信状況を確認してください',
                loadMoreErrorEn: "Couldn't load more notifications\nCheck your connection",
            });
        }
        return loader;
    };

    function hideUserMenu(userMenu) {
        if (!userMenu || userMenu.style.display !== 'block') return;
        userMenu.classList.add('chat-menu--hiding');
        setTimeout(() => {
            userMenu.style.display = 'none';
            userMenu.classList.remove('chat-menu--hiding');
        }, 200);
    }

    function positionMenu(menuElement, targetElement) {
        menuElement.classList.remove('chat-menu--hiding');

        const screenMargin = 10;
        const availableWidth = window.innerWidth - (screenMargin * 2);
        menuElement.style.maxWidth = `${availableWidth}px`;

        const wasOpen = menuElement.style.display === 'block' && menuElement.style.visibility !== 'hidden';
        menuElement.style.visibility = 'hidden';
        menuElement.style.display = 'block';
        // アイコン・行の線を入れてから測る（chat_kit.js）
        window.BIChatKit?.prepareMenu(menuElement);

        const menuRect = menuElement.getBoundingClientRect();
        const targetRect = targetElement.getBoundingClientRect();

        let top = (targetRect.top > menuRect.height + 10)
            ? (window.scrollY + targetRect.top - menuRect.height - 5)
            : (window.scrollY + targetRect.bottom + 5);

        let left = targetRect.left;
        if (left < screenMargin) {
            left = screenMargin;
        }
        if (left + menuRect.width > window.innerWidth - screenMargin) {
            left = window.innerWidth - menuRect.width - screenMargin;
        }

        menuElement.style.top = `${top}px`;
        menuElement.style.left = `${left}px`;
        menuElement.style.visibility = 'visible';
        window.BIChatKit?.popMenu(menuElement, targetElement, !wasOpen);
    }

    function bindUserMenuDelegation(config) {
        if (userMenuDelegationBound) return;
        const root = document.getElementById('notifications-root');
        const userMenu = document.getElementById('notification-user-menu');
        const userMenuActions = document.getElementById('notification-user-menu-actions');
        if (!root || !userMenu || !userMenuActions) return;

        const { lang, blockUserUrl } = config;
        userMenuDelegationBound = true;
        // iOS は touchstart のリスナーがないと :active が効かない（アイコンを押したときに縮める）
        root.addEventListener('touchstart', () => {}, { passive: true });

        function showUserMenu(targetElement, actorData) {
            userMenuActions.innerHTML = '';
            let itemCount = 0;

            if (actorData.mainAccountTag && actorData.mainAccountName) {
                itemCount++;
                const profileLink = document.createElement('a');
                const tag = actorData.mainAccountTag.startsWith('#')
                    ? actorData.mainAccountTag.substring(1)
                    : actorData.mainAccountTag;
                profileLink.href = `/${lang}/player/profile/${tag}`;
                const profileButton = document.createElement('button');
                profileButton.type = 'button';
                profileButton.className = 'chat-menu__action-btn';
                profileButton.dataset.icon = 'person';
                // プレイヤー名は利用者が付けたものなので、HTMLにせずテキストとして入れる
                // （文字と名前は chat_kit.js が1つの span にまとめ、名前の前で改行されないようにする）
                const accountName = document.createElement('b');
                accountName.textContent = actorData.mainAccountName;
                profileButton.append(
                    lang === 'ja' ? 'このユーザーのメインアカウント("' : 'View main account ("',
                    accountName,
                    lang === 'ja' ? '")の情報を見る' : '") profile',
                );
                profileLink.appendChild(profileButton);
                userMenuActions.appendChild(profileLink);
            }

            if (actorData.userId) {
                if (itemCount > 0) {
                    const separator = document.createElement('div');
                    separator.className = 'chat-menu__separator';
                    userMenuActions.appendChild(separator);
                }

                const blockButton = document.createElement('button');
                blockButton.type = 'button';
                blockButton.className = 'chat-menu__action-btn chat-menu__action-btn--danger';
                blockButton.dataset.icon = 'block';
                blockButton.textContent = lang === 'ja' ? 'このユーザーをブロック' : 'Block this user';
                blockButton.addEventListener('click', async () => {
                    const msg = lang === 'ja'
                        ? 'このユーザーをブロックしますか？\nブロックすると、このユーザーの投稿が非表示になります。'
                        : 'Block this user?\nTheir posts will be hidden.';
                    if (!confirm(msg)) return;
                    try {
                        const res = await fetch(blockUserUrl, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                blocked_user_id: actorData.userId,
                                blocked_anonymous_id: null,
                            }),
                        });
                        if (res.ok) {
                            hideUserMenu(userMenu);
                            window.biNotice(lang === 'ja' ? 'ユーザーをブロックしました' : 'Blocked the user');
                            if (window.notificationsFragment) {
                                await window.notificationsFragment.reloadPosts();
                            }
                        } else {
                            window.biNotice.fail(lang === 'ja' ? 'ブロックできませんでした' : "Couldn't block");
                        }
                    } catch {
                        window.biNotice.net();
                    }
                });
                userMenuActions.appendChild(blockButton);
            }

            if (itemCount === 0 && !actorData.userId) return;
            positionMenu(userMenu, targetElement);
        }

        root.addEventListener('click', (event) => {
            const icon = event.target.closest('.notification-user-icons__image--clickable');
            if (!icon) return;
            event.preventDefault();
            event.stopPropagation();
            // 開いているメニューを同じアイコンでもう一度押したら閉じる
            const open = userMenu.style.display === 'block' && !userMenu.classList.contains('chat-menu--hiding');
            if (window.BIChatKit?.isRetap(userMenu, icon, open)) {
                hideUserMenu(userMenu);
                return;
            }
            showUserMenu(icon, {
                userId: Number.isFinite(parseInt(icon.dataset.userId, 10))
                    ? parseInt(icon.dataset.userId, 10)
                    : null,
                mainAccountTag: icon.dataset.mainAccountTag,
                mainAccountName: icon.dataset.mainAccountName,
                userName: icon.dataset.userName,
            });
        });

        document.addEventListener('click', (event) => {
            if (!userMenu.contains(event.target) && !event.target.closest('.notification-user-icons__image--clickable')) {
                hideUserMenu(userMenu);
            }
        });
    }

    // フィルターのボタン（B-119 段階4）: 通知の種類を1つ選ぶ（隠したセレクトの選択肢をそのまま並べ、選ぶと閉じる）
    let notificationFilterControl = null;
    function bindFilterControl() {
        const F = window.BIBoardFilter;
        const button = document.getElementById('boardFilterButton');
        const select = document.getElementById('filterSelect');
        if (!F || !button || !select || notificationFilterControl) return;
        const options = () => [...select.options];
        notificationFilterControl = F.attach(button, {
            label: () => {
                const o = select.options[select.selectedIndex];
                return o ? o.textContent.trim() : '';
            },
            state: () => (select.value && select.value !== 'all' ? 'on' : ''),
            build(pop) {
                const [first, ...rest] = options();
                const pick = (value) => {
                    F.close();
                    if (select.value === value) return;
                    select.value = value;
                    select.dispatchEvent(new Event('change', { bubbles: true }));
                    notificationFilterControl.refresh();
                };
                // 「すべて表示」とほかの種類の間は、太い区切り
                if (first) F.option(F.section(pop), { label: first.textContent.trim(), on: select.value === first.value, onClick: () => pick(first.value) });
                const sec = F.section(pop);
                rest.forEach((o) => F.option(sec, { label: o.textContent.trim(), on: select.value === o.value, onClick: () => pick(o.value) }));
            },
        });
    }

    function bindShellControls() {
        bindFilterControl();
        const filterSelect = document.getElementById('filterSelect');
        const filterForm = document.getElementById('filterForm');
        if (filterSelect) {
            filterSelect.addEventListener('change', () => {
                if (window.notificationsFragment) {
                    window.notificationsFragment.setFilter(filterSelect.value);
                }
            });
        }
        if (filterForm) {
            filterForm.addEventListener('submit', (event) => {
                event.preventDefault();
            });
        }

        // 更新ボタン・引っ張って更新は board_shell.js（一覧を残したまま reloadPosts で取り直す）

        window.addEventListener('popstate', (event) => {
            if (!window.notificationsFragment) return;
            if (event.state?.notificationsBoard) {
                const state = event.state.notificationsBoard;
                const nextFilter = state.filter || 'all';
                window.notificationsFragment.filter = VALID_FILTERS.has(nextFilter) ? nextFilter : 'all';
            } else {
                window.notificationsFragment.applyStateFromUrl();
            }
            window.notificationsFragment.load({ updateHistory: false });
        });
    }

    window.initNotificationsShell = function initNotificationsShell(config) {
        bindUserMenuDelegation(config);
        bindShellControls();
    };
})();
