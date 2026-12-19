function createBoxCalculator({ isJa, data, initialBox, fallbackIcon }) {
    const storageKey = 'brawlInsightsBoxEvSubstitutesOpen';
    return withDropBoxMenu({
        isJa,
        data,
        initialBox,
        selectedBoxKey: 'starrdrop',

        // 初期状態で0だと結果が空になるため、通常の個数は1から始める
        starrDrops: 1,
        mythicDrops: '',
        legendaryDrops: '',
        openCount: 1,

        substitutes: {},
        substitutesOpen: false,
        invalid: false,
        expectedValues: {},
        rewardTypeIndexMap: {},

        init() {
            try {
                this.substitutesOpen = localStorage.getItem(storageKey) === 'true';
            } catch {
                // ストレージが使えない場合は閉じた状態で開始する
            }
            this.initRewardTypeIndexMap();
            if (this.initialBox && Object.prototype.hasOwnProperty.call(this.boxes, this.initialBox)) {
                this.selectedBoxKey = this.initialBox;
                this.expandBoxListFor(this.initialBox);
            }
        },

        toggleSubstitutes() {
            this.substitutesOpen = !this.substitutesOpen;
            try {
                localStorage.setItem(storageKey, String(this.substitutesOpen));
            } catch {
                // 保存できない場合もページ内の開閉は維持する
            }
        },

        get selectedSubstituteCount() {
            return this.availableSubstituteTypeKeys.filter(key => this.substitutes[key]).length;
        },

        initRewardTypeIndexMap() {
            // サーバーの表示順を優先する
            const keys = Array.isArray(this.data.reward_types_order) && this.data.reward_types_order.length > 0
                ? this.data.reward_types_order
                : Object.keys(this.rewardTypes);
            const map = {};
            keys.forEach((key, index) => {
                map[key] = index;
            });
            this.rewardTypeIndexMap = map;
        },

        get boxes() {
            return this.data.boxes || {};
        },

        get rewardTypes() {
            return this.data.reward_types || {};
        },

        get selectedBox() {
            return this.boxes[this.selectedBoxKey] || null;
        },

        get availableSubstituteTypeKeys() {
            const types = this.getSelectedBoxRewards()
                .filter(reward => this.getRewardSubstitute(reward))
                .map(reward => reward.type);
            return this.orderTypeKeys(new Set(types));
        },

        // 選択中のボックスの全報酬の行(レア度・確定枠を含む)
        getSelectedBoxRewards() {
            if (!this.selectedBox) return [];
            const box = this.selectedBox;
            const pools = box.has_rarity_selector ? Object.values(box.rarities) : [box];
            return pools.flatMap(pool => [...(pool.rewards || []), ...(pool.premium_rewards || [])]);
        },

        getRewardSubstitute(reward) {
            if (reward && reward.substitute && reward.substitute.type) return reward.substitute;
            const rewardType = this.rewardTypes[reward ? reward.type : ''] || {};
            return rewardType.substitute && rewardType.substitute.type ? rewardType.substitute : null;
        },

        get resultTypeKeys() {
            const resultKeys = [];
            // 代替報酬の種類は報酬の行ごとに異なる場合があるため、行ごとに集める
            for (const reward of this.getSelectedBoxRewards()) {
                const substitute = this.getRewardSubstitute(reward);
                if (this.substitutes[reward.type] && substitute && substitute.type) {
                    resultKeys.push(substitute.type);
                } else {
                    resultKeys.push(reward.type);
                }
            }
            return this.orderTypeKeys(new Set(resultKeys));
        },

        selectBox(boxKey) {
            this.selectedBoxKey = boxKey;
            const url = new URL(window.location.href);
            url.searchParams.set('box', boxKey);
            history.replaceState({}, '', url);
        },

        isStarrDropSelected() {
            return this.selectedBoxKey === 'starrdrop';
        },

        getBoxName(boxKey) {
            const box = this.boxes[boxKey];
            if (!box) return boxKey;
            return this.isJa ? box.name_ja : box.name_en;
        },

        getRewardType(typeKey) {
            return this.rewardTypes[typeKey] || {
                name_ja: typeKey,
                name_en: typeKey,
                icon: fallbackIcon
            };
        },

        // 選択中のボックスで、その報酬種類の行がすべて同じ特定キャラを指す場合(新キャラのボックス等)はその行を返す
        getBoxTargetRewardRow(typeKey) {
            const box = this.selectedBox;
            if (!box) return null;
            const rows = [];
            const addRows = (rewards) => {
                if (!Array.isArray(rewards)) return;
                rewards.forEach((reward) => {
                    if (reward && reward.type === typeKey) rows.push(reward);
                });
            };
            addRows(box.rewards);
            addRows(box.premium_rewards);
            Object.values(box.rarities || {}).forEach((rarity) => {
                addRows(rarity && rarity.rewards);
                addRows(rarity && rarity.premium_rewards);
            });
            if (rows.length === 0 || !rows[0].icon) return null;
            return rows.every((row) => row.icon === rows[0].icon) ? rows[0] : null;
        },

        getBoxRewardIcon(typeKey) {
            const row = this.getBoxTargetRewardRow(typeKey);
            return row ? row.icon : this.getRewardType(typeKey).icon;
        },

        getBoxRewardIcons(typeKey) {
            const row = this.getBoxTargetRewardRow(typeKey);
            if (row) return [row.icon];
            const rewardType = this.getRewardType(typeKey);
            if (Array.isArray(rewardType.icons) && rewardType.icons.length > 0) return rewardType.icons;
            return rewardType.icon ? [rewardType.icon] : [];
        },

        getBoxRewardName(typeKey) {
            const row = this.getBoxTargetRewardRow(typeKey);
            const rowName = row ? (this.isJa ? row.display_name_ja : row.display_name_en) : '';
            return rowName || this.getRewardName(typeKey);
        },

        getRewardName(typeKey) {
            const rewardType = this.getRewardType(typeKey);
            return this.isJa ? (rewardType.name_ja || typeKey) : (rewardType.name_en || typeKey);
        },

        orderTypeKeys(typeKeys) {
            return [...typeKeys].sort((a, b) => {
                const ai = this.rewardTypeIndexMap[a] ?? Number.MAX_SAFE_INTEGER;
                const bi = this.rewardTypeIndexMap[b] ?? Number.MAX_SAFE_INTEGER;
                if (ai === bi) return a.localeCompare(b);
                return ai - bi;
            });
        },

        parseAmount(value) {
            if (typeof value === 'number') return value;
            if (typeof value !== 'string') return Number(value) || 0;
            const trimmed = value.trim();
            if (trimmed.includes('-')) {
                const [minRaw, maxRaw] = trimmed.split('-', 2);
                const min = Number(minRaw);
                const max = Number(maxRaw);
                if (Number.isFinite(min) && Number.isFinite(max)) {
                    return (min + max) / 2;
                }
            }
            const parsed = Number(trimmed);
            return Number.isFinite(parsed) ? parsed : 0;
        },

        // 代替報酬1個分の量。範囲指定(例: 100-1000)のスキンは、排出対象スキンのレア度構成が分かればその平均で計算する
        getSubstituteAmount(reward, substitute) {
            const targets = reward && Array.isArray(reward.skin_targets) ? reward.skin_targets : [];
            const isRange = typeof substitute.amount === 'string' && substitute.amount.includes('-');
            if (!isRange || targets.length === 0 || !String(reward.type || '').endsWith('Skins')) {
                return this.parseAmount(substitute.amount);
            }
            const bandTypes = ['rareSkins', 'superRareSkins', 'epicSkins', 'mythicSkins', 'legendarySkins', 'hyperchargeSkins'];
            let total = 0;
            for (const skin of targets) {
                const rarity = Number(skin && skin.rarity);
                const bandType = Number.isFinite(rarity) && rarity > 0 ? bandTypes[Math.floor((rarity - 1) / 10)] : null;
                const bandSubstitute = bandType && this.rewardTypes[bandType] ? this.rewardTypes[bandType].substitute : null;
                if (!bandSubstitute || bandSubstitute.type !== substitute.type) {
                    return this.parseAmount(substitute.amount);
                }
                total += this.parseAmount(bandSubstitute.amount);
            }
            return total / targets.length;
        },

        // 表示用に丸めた確率の合計が1からずれるため、シミュレーターと同様に枠ごとに正規化する
        weightTotal(rows, key = 'probability') {
            return rows.reduce((sum, row) => sum + Math.max(0, Number(row[key]) || 0), 0);
        },

        splitMultiplier(box) {
            if (!box.split?.enabled) return 1;
            const rows = box.split.distribution || [];
            const weight = this.weightTotal(rows);
            if (!weight) return 1;
            return rows.reduce((sum, row) => row.probability > 0
                ? sum + row.count * row.probability / weight : sum, 0);
        },

        applyPool(totals, rewards, count) {
            if (!count || !rewards?.length) return;
            const weight = this.weightTotal(rewards);
            for (const reward of rewards) {
                if (!(reward.probability > 0)) continue;
                const substitute = this.substitutes[reward.type] && this.getRewardSubstitute(reward);
                const key = substitute ? substitute.type : reward.type;
                const amount = this.parseAmount(reward.amount);
                const units = substitute ? amount * this.getSubstituteAmount(reward, substitute) : amount;
                totals[key] = (totals[key] || 0) + units * count * reward.probability / weight;
            }
        },

        applyContainer(totals, container, count) {
            if (!container || !count) return;
            const items = container.items_per_open || this.selectedBox.items_per_open || 1;
            const premium = Math.min(items, Math.max(0, container.premium_drops || 0));
            this.applyPool(totals, container.rewards, count * (items - premium));
            this.applyPool(totals, container.premium_rewards, count * premium);
        },

        calculateEV() {
            const box = this.selectedBox;
            const isStarr = this.isStarrDropSelected();
            const counts = (isStarr ? [this.starrDrops, this.mythicDrops, this.legendaryDrops] : [this.openCount])
                .map(parseRewardCount);
            const invalid = counts.includes(null);
            this.invalid = invalid;
            const totals = {};
            if (box && !invalid) {
                const split = this.splitMultiplier(box);
                if (box.has_rarity_selector) {
                    const pools = Object.values(box.rarities);
                    const weight = this.weightTotal(pools, 'drop_probability');
                    for (const pool of pools) {
                        if (!(pool.drop_probability > 0)) continue;
                        this.applyContainer(totals, pool, counts[0] * split * pool.drop_probability / weight);
                    }
                    // 確定分には通常のレア度抽選を適用しない
                    if (isStarr) {
                        this.applyContainer(totals, box.rarities.mythic, counts[1] * split);
                        this.applyContainer(totals, box.rarities.legendary, counts[2] * split);
                    }
                } else {
                    this.applyContainer(totals, box, counts[0] * split);
                }
            }
            this.expectedValues = totals;
        },

        formatNumber(value) {
            const numeric = Number(value) || 0;
            let str;
            if (numeric === 0) str = '0.0000';
            else if (numeric >= 1000) str = numeric.toLocaleString('en-US', { maximumFractionDigits: 0 });
            else if (numeric >= 100) str = numeric.toFixed(1);
            else if (numeric >= 10) str = numeric.toFixed(2);
            else if (numeric >= 1) str = numeric.toFixed(3);
            else str = numeric.toFixed(4);

            const parts = str.split('.');
            if (parts.length > 1) {
                return `${parts[0]}<span class="cost-text-decimal">.${parts[1]}</span>`;
            }
            return str;
        }
    });
}
