function createTrophyCalculator({ milestones, keys, maxTrophy, highestUrl }) {
    return {
        startInput: '',
        endInput: String(maxTrophy),
        totals: null,
        loading: false,
        failed: false,
        invalid: false,
        reversed: false,

        async loadHighest() {
            if (this.loading) return;
            this.loading = true;
            this.failed = false;
            const previous = this.startInput;
            try {
                const params = new URLSearchParams({ player_tag: this.$refs.player.value });
                const response = await fetch(`${highestUrl}?${params}`, { cache: 'no-store' });
                if (!response.ok) throw new Error();
                const { highest } = await response.json();
                if (!Number.isSafeInteger(highest) || highest < 0) throw new Error();
                // 取得中に手入力された場合はその値を優先する
                if (previous === this.startInput) this.startInput = String(highest);
            } catch {
                this.failed = true;
            } finally {
                this.loading = false;
            }
        },

        calculateRewards() {
            const start = parseRewardCount(this.startInput);
            const end = parseRewardCount(this.endInput);
            const invalid = start === null || end === null;
            this.invalid = invalid;
            this.reversed = !invalid && start > end;
            if (invalid || start > end) {
                this.totals = null;
                return;
            }
            const totals = Object.fromEntries(keys.map(key => [key, 0]));
            for (const milestone of milestones) {
                const trophy = milestone.trophy;
                if (start < trophy && trophy <= end) {
                    for (const reward of milestone.rewards) {
                        totals[reward.type] = (totals[reward.type] || 0) + reward.amount;
                    }
                }
            }

            this.totals = totals;
        },
    };
}
