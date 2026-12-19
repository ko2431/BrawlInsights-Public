// カスタム計算と残り必要コスト計算で単価を共有する
const upgradeItems = {
    gadget: { level: 7, coins: 1000 },
    starPower: { level: 9, coins: 2000 },
    normalGear: { level: 8, coins: 1000 },
    hyperrareGear: { level: 8, coins: 1500 },
    mythicGear: { level: 10, coins: 2000 },
    hypercharge: { level: 11, coins: 5000 },
    buffie: { level: 1, coins: 1000, powerPoints: 2000 },
};

function upgradeTotal(powerPoints, coins, amounts, count = 1) {
    for (const [key, amount] of Object.entries(amounts)) {
        coins += upgradeItems[key].coins * amount;
        powerPoints += (upgradeItems[key].powerPoints || 0) * amount;
    }
    return { powerPoints: powerPoints * count, coins: coins * count };
}

function upgradeCalculator({ accounts, playerUrl, powerCosts }) {
    return {
        remaining: false,
        power: { from: 1, to: 11 },
        brawlerCount: 1,
        accessories: Object.fromEntries(Object.keys(upgradeItems).map(key => [key, 0])),
        scope: { power: 'all', gadget: 'one', starPower: 'one', normalGear: '2', hypercharge: 'complete', buffie: 'complete' },
        selectedTag: window.BIPlayerAccount.load(accounts),
        player: null,
        loading: false,
        failed: false,

        changeTab(remaining) {
            if (this.remaining === remaining) return;
            this.remaining = remaining;
            this.$nextTick(() => window.biGlassTabs.scrollToTop(this.$refs.tabs));
            if (remaining && this.selectedTag && !this.player && !this.loading) this.loadPlayer();
        },

        async loadPlayer() {
            if (this.loading || !this.selectedTag) return;
            this.loading = true;
            this.failed = false;
            this.player = null;
            const tag = this.selectedTag;
            try {
                const params = new URLSearchParams({ player_tag: tag });
                const response = await fetch(`${playerUrl}?${params}`, { cache: 'no-store' });
                if (!response.ok) throw new Error();
                const data = await response.json();
                if (!data?.power) throw new Error();
                this.player = data;
            } catch {
                this.failed = true;
            } finally {
                this.loading = false;
            }
        },

        selectPlayer(tag) {
            this.selectedTag = tag;
            window.BIPlayerAccount.save(tag);
            this.loadPlayer();
        },

        setPower(side, value) {
            const { from, to } = this.power;
            if (side === 'from') this.power.from = Math.max(1, Math.min(to - 1, value));
            else this.power.to = Math.min(11, Math.max(from + 1, value));
            for (const key of Object.keys(upgradeItems)) {
                if (this.locked(key)) this.accessories[key] = 0;
            }
        },

        locked(key) {
            return this.power.to < upgradeItems[key].level;
        },

        jumpOnTrack(event) {
            const { left, width } = this.$refs.track.getBoundingClientRect();
            this.jumpTo(1 + Math.round(10 * (event.clientX - left) / width));
        },

        // 目盛りを押したときは近い方のつまみを動かす
        jumpTo(level) {
            const { from, to } = this.power;
            this.setPower(Math.abs(level - from) <= Math.abs(level - to) ? 'from' : 'to', level);
        },

        get totals() {
            if (this.remaining) {
                if (!this.player) return null;
                const { powerPoints, coins } = this.scope.power === 'none'
                    ? { powerPoints: 0, coins: 0 } : this.player.power[this.scope.power];
                const amounts = {};
                for (const [key, mode] of Object.entries(this.scope)) {
                    if (key !== 'power' && mode !== 'none') amounts[key] = this.player[key][mode];
                }
                return upgradeTotal(powerPoints, coins, amounts);
            }
            // 最大までの残額の差を使い、両タブでパワーのコスト表を統一する
            const [pp, coins] = powerCosts[this.power.from];
            const [endPP, endCoins] = powerCosts[this.power.to];
            return upgradeTotal(pp - endPP, coins - endCoins, this.accessories, this.brawlerCount);
        },
    };
}
