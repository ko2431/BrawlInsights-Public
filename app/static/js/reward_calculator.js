// 空欄は0個。符号・小数点を削って別の個数に変換しない。
function parseRewardCount(value) {
    const text = String(value).normalize('NFKC').trim();
    if (text === '') return 0;
    if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(text)) return null;
    const digits = text.replace(/,/g, '');
    return digits.length <= 9 ? Number(digits) : null;
}
