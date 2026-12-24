import ipaddress
import re
import os
import datetime
from typing import Any, Union, Optional
from fastapi import Request

# プレイヤータグ関連の関数
def format_tag(input: str) -> str:
    """プレイヤータグを正しい形式にする。

    Args:
        input (str): ユーザーから入力された、または正しくない形式の可能性があるプレイヤータグの文字列。

    Returns:
        str: 正しい形式("#XXXXXXX")のプレイヤータグ。
    """
    input = input.replace("#", "") # まず"#"をすべて取る
    input = "#" + input.upper() # 大文字にして、最初に"#"をつける
    input = input.replace("O", "0") # オーをゼロに変換
    return input

def confirm_tag(formatted_tag: str) -> bool:
    """プレイヤータグが正しい文字(0289CGJLPQRUVY)のみで構成されているか確認する。

    Args:
        formatted_tag (str): "#XXXXXXX"の形式のプレイヤータグ。

    Returns:
        bool: プレイヤータグが正しい文字のみで構成されているかどうか。正しければTrue
    """
    pattern = f"^#[0289CGJLPQRUVY]+$"
    return bool(re.match(pattern, formatted_tag))

# トロフィー・ランク関係の簡単な計算をする関数
def calc_tier(highest_trophies: Union[int, float]) -> int:
    """最多トロフィーの値からグレードを計算する。

    Args:
        highest_trophies (Union[int, float]): キャラクターの最多トロフィー。

    Returns:
        int: グレード(1-50)。最大グレードの場合は51-54のいずれか。トロフィーの値が負の場合は1。
    """
    if 0 <= highest_trophies < 1200:
        return int(- ( - (highest_trophies + 1) // 20 )) if highest_trophies <= 1000 else 51
    elif 1200 <= highest_trophies < 1500:
        return 52
    elif 1500 <= highest_trophies < 2000:
        return 53
    elif highest_trophies >= 2000:
        return 54
    else:
        return 1

def calc_old_tier(highest_trophies: Union[int, float]) -> int:
    """最多トロフィーの値から旧バージョンのランクを計算する。

    Args:
        highest_trophies (Union[int, float]): キャラクターの最多トロフィー。

    Returns:
        int: ランク(1-35)。トロフィーの値が負の場合は1。
    """
    if highest_trophies < 10: return 1
    elif 10 <= highest_trophies < 20: return 2
    elif 20 <= highest_trophies < 30: return 3
    elif 30 <= highest_trophies < 40: return 4
    elif 40 <= highest_trophies < 60: return 5
    elif 60 <= highest_trophies < 80: return 6
    elif 80 <= highest_trophies < 100: return 7
    elif 100 <= highest_trophies < 120: return 8
    elif 120 <= highest_trophies < 140: return 9
    elif 140 <= highest_trophies < 160: return 10
    elif 160 <= highest_trophies < 180: return 11
    elif 180 <= highest_trophies < 220: return 12
    elif 220 <= highest_trophies < 260: return 13
    elif 260 <= highest_trophies < 300: return 14
    elif 300 <= highest_trophies < 340: return 15
    elif 340 <= highest_trophies < 380: return 16
    elif 380 <= highest_trophies < 420: return 17
    elif 420 <= highest_trophies < 460: return 18
    elif 460 <= highest_trophies < 500: return 19
    elif 500 <= highest_trophies < 550: return 20
    elif 550 <= highest_trophies < 600: return 21
    elif 600 <= highest_trophies < 650: return 22
    elif 650 <= highest_trophies < 700: return 23
    elif 700 <= highest_trophies < 750: return 24
    elif 750 <= highest_trophies < 800: return 25
    elif 800 <= highest_trophies < 850: return 26
    elif 850 <= highest_trophies < 900: return 27
    elif 900 <= highest_trophies < 950: return 28
    elif 950 <= highest_trophies < 1000: return 29
    elif 1000 <= highest_trophies < 1050: return 30
    elif 1050 <= highest_trophies < 1100: return 31
    elif 1100 <= highest_trophies < 1150: return 32
    elif 1150 <= highest_trophies < 1200: return 33
    elif 1200 <= highest_trophies < 1250: return 34
    else: return 35

def calc_ranked_rank(ranked_score: int) -> int:
    """ガチバトルスコアからガチバトルランク番号を計算します。

    Args:
        ranked_score (int): ガチバトルランクスコア

    Returns:
        int: ガチバトルランク番号(スコア0以下の場合はランク番号0=ランクなしが返る。)
    """
    if ranked_score <= 0: return 0
    elif 0 < ranked_score < 250: return 1
    elif 250 <= ranked_score < 500: return 2
    elif 500 <= ranked_score < 750: return 3
    elif 750 <= ranked_score < 1000: return 4
    elif 1000 <= ranked_score < 1250: return 5
    elif 1250 <= ranked_score < 1500: return 6
    elif 1500 <= ranked_score < 2000: return 7
    elif 2000 <= ranked_score < 2500: return 8
    elif 2500 <= ranked_score < 3000: return 9
    elif 3000 <= ranked_score < 3500: return 10
    elif 3500 <= ranked_score < 4000: return 11
    elif 4000 <= ranked_score < 4500: return 12
    elif 4500 <= ranked_score < 5000: return 13
    elif 5000 <= ranked_score < 5500: return 14
    elif 5500 <= ranked_score < 6000: return 15
    elif 6000 <= ranked_score < 6750: return 16
    elif 6750 <= ranked_score < 7500: return 17
    elif 7500 <= ranked_score < 8250: return 18
    elif 8250 <= ranked_score < 9250: return 19
    elif 9250 <= ranked_score < 10250: return 20
    elif 10250 <= ranked_score < 11250: return 21
    elif ranked_score >= 11250: return 22

# [この部分は公開用リポジトリでは非公開にされています]

def calc_mastery_rank(score: int | float) -> int:
    """マスタリーのスコアからランクを計算する。

    Args:
        score (int | float): マスタリースコア

    Returns:
        int: ランク
    """
    if score < 300:
        return 0
    elif 300 <= score < 800:
        return 1
    elif 800 <= score < 1500:
        return 2
    elif 1500 <= score < 2600:
        return 3
    elif 2600 <= score < 4000:
        return 4
    elif 4000 <= score < 5800:
        return 5
    elif 5800 <= score < 10300:
        return 6
    elif 10300 <= score < 16800:
        return 7
    elif 16800 <= score < 24800:
        return 8
    elif score >= 24800:
        return 9

# 改名履歴・クラブ履歴の辞書のアップデート用
def update_logdict(logdict: dict[str, str | None], current_value: str | None) -> dict[str, str | None]:
    """
    改名履歴・クラブ履歴をアップデートします。
    
    Args:
        name_history: 日付をキー、文字列またはNoneを値とする辞書
        current_name: 現在の値、またはNone
    
    Returns:
        更新された履歴辞書
    """
    # 履歴が空の場合は、今日の日付で現在の名前を追加
    if not logdict:
        today_str = format_utc_date(datetime.datetime.now(datetime.timezone.utc).date())
        logdict[today_str] = current_value
        return logdict
    
    # キーを日付でソートして最新の履歴を取得
    sorted_dates = sorted(logdict.keys())
    latest_date = sorted_dates[-1]
    latest_name = logdict[latest_date]
    
    if latest_date.startswith("1") and ((latest_name == current_value) or (latest_name is None and current_value is None)):
        # もし最新の履歴が1で始まる(v8からの名前しかない)で、かつ最新の履歴と今の値が同じ時は、最新の履歴を消して今の値を追加する
        logdict.pop(latest_date)
        logdict[format_utc_date()] = current_value
    
    # 最新の履歴と現在の名前を比較
    if latest_name != current_value:
        # 名前が変わっていれば、今日の日付で新しい履歴を追加
        logdict[format_utc_date()] = current_value
    
    return logdict

# 日時関連
def parse_api_utc_datetime(date_str: str) -> datetime.datetime:
    """
    Brawl Stars APIのUTC日時の文字列 ('2025-01-01 23:59:00Z' 形式) を datetime オブジェクトに変換します。形式が不正な場合はValueErrorが発生します。
    
    Args:
        date_str: UTCタイムゾーンの日時を表す文字列(Brawl Stars APIの形式)
        
    Returns:
        UTCタイムゾーン情報付きのdatetimeオブジェクト
    """
    try:
        # フォーマットに従ってパース
        # %Y: 4桁の年, %m: 2桁の月, %d: 2桁の日
        # %H: 24時間表記の時, %M: 分, %S: 秒, %f: マイクロ秒
        dt = datetime.datetime.strptime(date_str, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=datetime.timezone.utc)
        # すでにUTCとして解釈されている
        return dt
    except ValueError as e:
        raise ValueError(f"日時文字列のフォーマットが不正です: {e}")

def parse_utc_datetime(date_str: str) -> datetime.datetime:
    """
    UTC日時の文字列 ('2025-01-01 23:59:00Z' 形式) を datetime オブジェクトに変換します
    
    Args:
        date_str: UTCタイムゾーンの日時を表す文字列
        
    Returns:
        UTCタイムゾーン情報付きのdatetimeオブジェクト
    """
    # 'Z'がついている場合はUTCを表すため、それを除去
    if date_str.endswith('Z'):
        date_str = date_str[:-1]
        
    # 文字列をdatetimeに変換し、UTCタイムゾーンを設定
    dt = datetime.datetime.fromisoformat(date_str).replace(tzinfo=datetime.timezone.utc)
    return dt

def format_utc_datetime(dt: datetime.datetime = None) -> str:
    """
    datetime オブジェクトを UTC日時の文字列 ('2025-01-01 23:59:00Z' 形式) に変換します。引数が渡されなかった場合、現在時刻を使用。
    
    Args:
        dt: datetime オブジェクト（タイムゾーン情報がなければUTCとして扱う。タイムゾーン情報があればUTCに自動変換）
        
    Returns:
        UTC日時を表す文字列
    """
    # 引数が渡されなかった場合、現在時刻を使用
    if not dt:
        dt = datetime.datetime.now(datetime.timezone.utc)
    # タイムゾーン情報がない場合は、UTCとして扱う
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    # 違うタイムゾーンの場合は、UTCに変換
    elif dt.tzinfo != datetime.timezone.utc:
        dt = dt.astimezone(datetime.timezone.utc)
        
    # フォーマット
    return dt.strftime('%Y-%m-%d %H:%M:%SZ')

def parse_utc_date(date_str: str) -> datetime.date:
    """
    UTC日付の文字列 ('2025-01-01' 形式) を date オブジェクトに変換します
    
    Args:
        date_str: 日付を表す文字列
        
    Returns:
        dateオブジェクト
    """
    return datetime.date.fromisoformat(date_str)

def format_utc_date(date_obj: datetime.date = None) -> str:
    """
    date オブジェクトを UTC日付の文字列 ('2025-01-01' 形式) に変換します。引数が渡されなかった場合、現在UTC日付を使用。
    
    Args:
        date_obj: date オブジェクト
        
    Returns:
        日付を表す文字列
    """
    # 引数が渡されなかった場合、現在時刻を使用
    if not date_obj:
        date_obj = datetime.datetime.now(datetime.timezone.utc).date()
    return date_obj.isoformat()

def is_expired(expiration_datetime: Optional[datetime.datetime]) -> bool:
    """
    与えられた期限が現在時刻（UTC）を過ぎているかどうかを判定する。
    
    Args:
        expiration_datetime: 確認する期限（datetime型、タイムゾーン情報付きUTC）。タイムゾーン情報がない場合UTCとみなす。
        
    Returns:
        bool: 期限が過ぎていればTrue、まだであればFalse。期限がNoneの場合はFlase。
    """
    # 引数のチェック
    if expiration_datetime is None:
        return False  # 期限がNoneの場合は期限切れではない
    
    # タイムゾーン情報がない場合はUTCと見なす
    if expiration_datetime.tzinfo is None:
        expiration_datetime = expiration_datetime.replace(tzinfo=datetime.timezone.utc)
    
    # 現在のUTC時刻を取得
    current_utc = datetime.datetime.now(datetime.timezone.utc)
    
    # 期限と現在時刻を比較
    return current_utc > expiration_datetime

def get_first_thursdays(limit: int = 1) -> list[datetime.date]:
    """トロフィーシーズン切り替え日である、月の第1木曜日を取得していく関数。

    Args:
        limit (int, optional): 取得数。デフォルトは1。

    Returns:
        list[datetime.date]: 第1木曜日のリスト。最も最近(過去)のものが最初になっている。
    """
    today = datetime.datetime.now(datetime.timezone.utc).date()
    results = []
    # ヘルパー関数: 指定された年・月の第1木曜日を取得
    def first_thursday(year: int, month: int) -> datetime.date:
        d = datetime.date(year, month, 1)
        while d.weekday() != 3: # 0=Mon, ..., 3=Thu
            d += datetime.timedelta(days=1)
        return d
    
    # 現在の月から1か月ずつ遡っていく
    year, month = today.year, today.month
    
    while len(results) < limit:
        ft = first_thursday(year, month)
        if ft <= today:
            results.append(ft)
        # 月を1つ前へ
        if month == 1:
            month = 12
            year -= 1
        else:
            month -= 1
            
    return results

def _get_season_start_dt(year: int, month: int) -> datetime.datetime:
    """
    指定された年月のガチバトルシーズン開始日時（第3木曜日UTC8時 = JST17時）を計算します。

    Args:
        year (int): 年
        month (int): 月

    Returns:
        datetime.datetime: シーズン開始日時 (UTC)
    """
    # 月の初日を取得します
    first_day_of_month = datetime.date(year, month, 1)
    # 月の初日の曜日を取得します (月曜日=0, ..., 木曜日=3, ..., 日曜日=6)
    weekday_of_first_day = first_day_of_month.weekday()
    
    # 最初の木曜日が月の何日かを計算します
    # (3 - weekday_of_first_day + 7) % 7 で、初日から見て次の木曜日まで何日あるかがわかります
    days_to_first_thursday = (3 - weekday_of_first_day + 7) % 7
    first_thursday = 1 + days_to_first_thursday
    
    # 第3木曜日は、最初の木曜日の14日後です
    third_thursday = first_thursday + 14
    
    # 第3木曜日のUTC午前8時のdatetimeオブジェクトを作成して返します(以前はUTC9時だったが、アップデートでJST17時に変更された)
    return datetime.datetime(year, month, third_thursday, 8, 0, 0, tzinfo=datetime.timezone.utc)

def calc_ranked_season(dt: datetime.datetime | None = None) -> int:
    """ガチバトルのシーズン番号を、日時をもとに計算する。

    Args:
        dt (datetime.datetime | None): 日時。未指定の場合は現在UTC日時を使用。

    Returns:
        int: シーズン番号
    """
    if not dt:
        dt = datetime.datetime.now(datetime.timezone.utc)
        
    # dtにタイムゾーンがない場合はutcを付与、utc以外のタイムゾーンが付与されている場合はutcに変換
    if dt.tzinfo is None:
        # タイムゾーン情報がないnaiveなdatetimeの場合は、UTCとして扱います
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    else:
        # タイムゾーン情報があるawareなdatetimeの場合は、UTCに変換します
        dt = dt.astimezone(datetime.timezone.utc)
    
    # シーズン番号を求める。
    # 基準となるシーズン情報 (2025年6月 -> シーズン34)
    base_year = 2025
    base_month = 6
    base_season_number = 34

    # 判定対象の日時が含まれる月のシーズン開始日時を取得します
    this_month_season_start = _get_season_start_dt(dt.year, dt.month)
    
    # シーズンが属する年月を特定します
    season_year = dt.year
    season_month = dt.month
    
    # もし判定対象の日時が、その月のシーズン開始日時よりも前であれば、
    # その日時は前月のシーズンに属することになります。
    if dt < this_month_season_start:
        season_month -= 1
        # 月が0になった場合は、前年の12月を意味します
        if season_month == 0:
            season_month = 12
            season_year -= 1

    # 基準となる年月からの月差を計算します
    # (年の差 × 12ヶ月) + 月の差
    month_diff = (season_year - base_year) * 12 + (season_month - base_month)
    
    # 基準となるシーズン番号に月差を加算して、現在のシーズン番号を算出します
    current_season_number = base_season_number + month_diff
        
    return current_season_number

def get_ranked_season_period(season_number: int) -> tuple[datetime.date, datetime.date]:
    """
    ガチバトルシーズン番号に対応する開始日と終了日を取得します。

    Args:
        season_number (int): シーズン番号。

    Returns:
        tuple[datetime.date, datetime.date]: (開始日, 終了日) のタプル。

    Raises:
        ValueError: サポートされていないシーズン番号の場合。
    """
    if season_number == 31:
        # シーズン31は期間が特殊なため、ハードコードで対応します
        return (datetime.date(2025, 3, 3), datetime.date(2025, 4, 16))

    if season_number < 31:
        raise ValueError("シーズン31より前のシーズンはサポートされていません。")

    # 基準となるシーズン情報 (2025年6月 -> シーズン34) を使って計算します
    base_year = 2025
    base_month = 6
    base_season_number = 34

    # 基準からの月差を計算します
    month_diff = season_number - base_season_number

    # 基準月を0-indexed (0～11) に変換して月差を加え、12で割った商を年のオフセット、
    # 剰余を月のオフセットとして扱います。
    # 例: 基準が6月(5)で差が+7ヶ月 -> 5 + 7 = 12 -> 12//12=1(年), 12%12=0(月) -> 1年後の1月
    total_months_offset = (base_month - 1) + month_diff
    year_offset = total_months_offset // 12
    
    target_year = base_year + year_offset
    target_month = total_months_offset % 12 + 1

    # シーズン開始日時と、次のシーズンの開始日時を取得します
    season_start_dt = _get_season_start_dt(target_year, target_month)

    # 次の月の年月を計算します
    next_season_year = target_year
    next_season_month = target_month + 1
    if next_season_month > 12:
        next_season_month = 1
        next_season_year += 1
    
    next_season_start_dt = _get_season_start_dt(next_season_year, next_season_month)

    start_date = season_start_dt.date()
    # 終了日は、次のシーズンの開始日の1日前です
    end_date = next_season_start_dt.date() - datetime.timedelta(days=1)

    return (start_date, end_date)

def get_ranked_seasons_for_filter() -> list[dict]:
    """
    HTMLのプルダウンメニュー用に、シーズン31から現在のシーズンまでのリストを生成します。
    """
    seasons = []
    # 現在のシーズン番号を取得します（この関数はUTC8時の切替を考慮済み）
    current_season_num = calc_ranked_season()

    # 現在のシーズンからシーズン31まで、降順でループ処理します
    for season_num in range(current_season_num, 30, -1):
        start_date, end_date = get_ranked_season_period(season_num)

        # 表示用文字列（日本語）を生成します
        if season_num == current_season_num:
            display_ja = f"シーズン{season_num} (現在のシーズン)"
        elif start_date.year == end_date.year:
            display_ja = f"シーズン{season_num} ({start_date.year}年{start_date.month}-{end_date.month}月)"
        else:
            # 年をまたぐ場合
            display_ja = f"シーズン{season_num} ({start_date.year}年{start_date.month}月 - {end_date.year}年{end_date.month}月)"

        # 表示用文字列（英語）を生成します
        if season_num == current_season_num:
            display_en = f"Season {season_num} (Current Season)"
        elif start_date.year == end_date.year:
            display_en = f"Season {season_num} ({start_date.strftime('%b')} - {end_date.strftime('%b')} {end_date.year})"
        else:
            # 年をまたぐ場合
            display_en = f"Season {season_num} ({start_date.strftime('%b %Y')} - {end_date.strftime('%b %Y')})"


        seasons.append({
            "number": season_num,
            "display_ja": display_ja,
            "display_en": display_en,
            # JavaScriptで扱いやすいように、日付を 'YYYY-MM-DD' 形式の文字列で渡します
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        })

    return seasons

def format_display_datetime(dt: datetime.datetime, lang: str = "ja") -> str:
    """
    管理者ページでの表示用に日時をフォーマットします。
    - 今日、昨日の場合は特別な文字列を返す
    - 今年の場合は年を省略する
    - 昨年以前の場合は年月日を含む
    """
    if not isinstance(dt, datetime.datetime):
        return "" # datetimeオブジェクトでない場合は空文字を返す

    # 日本のタイムゾーン（JST, UTC+9）
    jst = datetime.timezone(datetime.timedelta(hours=9))
    now_jst = datetime.datetime.now(jst)
    dt_jst = dt.astimezone(jst)

    # 日付部分の比較
    today = now_jst.date()
    yesterday = today - datetime.timedelta(days=1)
    
    date_part = dt_jst.date()
    time_part = dt_jst.strftime('%H:%M:%S')

    if date_part == today:
        if lang == "ja":
            return f"今日 {time_part}"
        else:
            return f"Today {time_part}"
            
    if date_part == yesterday:
        if lang == "ja":
            return f"昨日 {time_part}"
        else:
            return f"Yesterday {time_part}"

    if date_part.year == today.year:
        # 今年の場合: MM-DD HH:MM:SS
        return dt_jst.strftime('%m-%d %H:%M:%S')
    else:
        # 昨年以前の場合: YYYY-MM-DD HH:MM:SS
        return dt_jst.strftime('%Y-%m-%d %H:%M:%S')

# スキン名関連
# 英語名で大文字のまま残す単語（キャラ名の MAX や、コラボ・チーム名の略称）。既存のスキン名の書き方に合わせる
SKIN_NAME_UPPER_WORDS = frozenset({
    "MAX", "HMBLE", "DJ", "MC", "GT", "RJ", "PSG", "LDU", "UNO", "DIY", "CCTV", "RGB",
})
_ROMAN_NUMERAL_RE = re.compile(r"^(?=[IVX])X{0,3}(?:IX|IV|V?I{0,3})$")


def format_skin_name_en(name: str | None) -> str:
    """公式API・BSInfoの大文字のスキン名を、単語の先頭だけ大文字の表記にそろえる。

    例: "STARR PATROL BIBI III" -> "Starr Patrol Bibi III", "BELLENSTEIN'S MONSTER" -> "Bellenstein's Monster",
        "CRAZY RACCOON MAX" -> "Crazy Raccoon MAX"
    """
    if not name:
        return ""
    words: list[str] = []
    for word in name.split():
        upper = word.upper()
        if upper in SKIN_NAME_UPPER_WORDS or _ROMAN_NUMERAL_RE.match(upper):
            words.append(upper)
            continue
        # str.title() はアポストロフィの後ろも大文字にする（"Brawlentine'S"）ため、ハイフン区切りごとに先頭だけ大文字にする
        words.append("-".join(part[:1].upper() + part[1:].lower() for part in word.split("-")))
    return " ".join(words)


# ゲーム内の色指定タグ（<c00cc00>…</c>・<c2>…</c> など）。BSInfo のアクセサリーの説明文に含まれる
_GAME_COLOR_TAG_RE = re.compile(r"<c(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9])>|</c>")


def strip_game_color_tags(text: str | None) -> str | None:
    """ゲーム内の色指定タグを除き、中の文字列だけを残す。

    例: "HPが<c00cc00>60％</c>以下" -> "HPが60％以下"
    """
    if not text:
        return text
    return _GAME_COLOR_TAG_RE.sub("", text)


# プレイヤーアイコン関連
def get_icon_path(icon_id: int | None) -> str:
    if icon_id:
        return f"static/images/player_icon/{icon_id}.webp"
    return "static/images/player_icon/0.png"

# 自動追跡関連
def calc_auto_activate_hours(b: int, highest_trophies: int, ranked_highest_score: int, ranked_current_score: int, solo_pl_rank: int) -> int:
    """自動追跡機能を自動で有効化する時間を計算します。

    Args:
        b (int): 現在利用可能なキャラクター数。
        highest_trophies (int): 最多トロフィー数。
        ranked_highest_score (int): ガチバトル最高スコア。
        ranked_current_score (int): ガチバトル現在スコア。
        solo_pl_rank (int): 旧ソロパワーリーグ最高ランク。

    Returns:
        int: 有効化時間。単位は時間。
    """
    if (highest_trophies >= b * 2000) or (ranked_highest_score >= 15500) or (ranked_current_score >= 12000): return 102
    elif (highest_trophies >= b * 1960) or (ranked_highest_score >= 14600) or (ranked_current_score >= 11800): return 96
    elif (highest_trophies >= b * 1920) or (ranked_highest_score >= 13800) or (ranked_current_score >= 11600): return 90
    elif (highest_trophies >= b * 1880) or (ranked_highest_score >= 13100) or (ranked_current_score >= 11500) or (solo_pl_rank >= 19): return 84
    elif (highest_trophies >= b * 1840) or (ranked_highest_score >= 12500) or (ranked_current_score >= 11400): return 78
    elif (highest_trophies >= b * 1800) or (ranked_highest_score >= 12100) or (ranked_current_score >= 11300): return 72
    elif (highest_trophies >= b * 1760) or (ranked_highest_score >= 11850) or (ranked_current_score >= 11200): return 66
    elif (highest_trophies >= b * 1720) or (ranked_highest_score >= 11650) or (ranked_current_score >= 11100) or (solo_pl_rank >= 18): return 60
    elif (highest_trophies >= b * 1680) or (ranked_highest_score >= 11450) or (ranked_current_score >= 11000): return 54
    elif (highest_trophies >= b * 1640) or (ranked_highest_score >= 11250) or (ranked_current_score >= 10900): return 48
    elif (highest_trophies >= b * 1600) or (ranked_highest_score >= 11050) or (ranked_current_score >= 10700): return 44
    elif (highest_trophies >= b * 1570) or (ranked_highest_score >= 10850) or (ranked_current_score >= 10500) or (solo_pl_rank >= 17): return 40
    elif (highest_trophies >= b * 1540) or (ranked_highest_score >= 10650) or (ranked_current_score >= 10300): return 36
    elif (highest_trophies >= b * 1510) or (ranked_highest_score >= 10450) or (ranked_current_score >= 10100): return 32
    elif (highest_trophies >= b * 1480) or (ranked_highest_score >= 10250) or (ranked_current_score >= 9900): return 28
    elif (highest_trophies >= b * 1450) or (ranked_highest_score >= 10050) or (ranked_current_score >= 9700) or (solo_pl_rank >= 16): return 24
    elif (highest_trophies >= b * 1420) or (ranked_highest_score >= 9850) or (ranked_current_score >= 9500): return 21
    elif (highest_trophies >= b * 1390) or (ranked_highest_score >= 9650) or (ranked_current_score >= 9300): return 18
    elif (highest_trophies >= b * 1360) or (ranked_highest_score >= 9450) or (ranked_current_score >= 9100) or (solo_pl_rank >= 15): return 15
    elif (highest_trophies >= b * 1330) or (ranked_highest_score >= 9250) or (ranked_current_score >= 8900): return 12
    elif (highest_trophies >= b * 1300) or (ranked_highest_score >= 9050) or (ranked_current_score >= 8700): return 9
    elif (highest_trophies >= b * 1270) or (ranked_highest_score >= 8850) or (ranked_current_score >= 8500) or (solo_pl_rank >= 14): return 7
    elif (highest_trophies >= b * 1240) or (ranked_highest_score >= 8650) or (ranked_current_score >= 8300): return 5
    elif (highest_trophies >= b * 1220) or (ranked_highest_score >= 8450) or (ranked_current_score >= 8100): return 3
    elif (highest_trophies >= b * 1200) or (ranked_highest_score >= 8250) or (ranked_current_score >= 7900) or (solo_pl_rank >= 13): return 1
    else: return 0

# IPアドレス関連
def get_normalized_ip(ip_str: str | None) -> str | None:
    """
    IPアドレス文字列を受け取り、正規化された文字列を返す。
    無効なIPアドレスの場合はNoneを返す。
    """
    if not ip_str:
        return None
    try:
        # ipaddressオブジェクトに変換し、str()で正規化された文字列表現を得る
        ip_obj = ipaddress.ip_address(ip_str)
        # .compressed を使っても同様の結果が得られます
        return str(ip_obj)
    except ValueError:
        # 無効なIPアドレス形式の場合はNoneを返す
        return None

def get_remote_ip(request: Request) -> str:
    """
    リクエストから信頼できるクライアントIPアドレスを取得します。
    Cloudflareのヘッダー(CF-Connecting-IP)を最優先し、次に X-Forwarded-For の先頭、
    最後に直接の接続元IPを確認します。
    取得したIPは正規化され、不正な形式（攻撃コード等）の場合はフォールバックします。
    """
    # 1. Cloudflareヘッダー
    cf_ip = request.headers.get("CF-Connecting-IP")
    normalized_cf = get_normalized_ip(cf_ip)
    if normalized_cf:
        return normalized_cf

    # 2. X-Forwarded-For (プロキシ経由)
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        # 最初の要素を取得
        first_xff = xff.split(",")[0].strip()
        normalized_xff = get_normalized_ip(first_xff)
        if normalized_xff:
            return normalized_xff

    # 3. フォールバック: 直接の接続元
    return get_normalized_ip(request.client.host) or "0.0.0.0"

def format_last_played_time(dt: datetime.datetime, lang: str = "ja") -> str:
    """最終プレイ時間を指定された形式にフォーマットする。
    1日以上の場合は、d日h時間前 (0時間でも略さない)
    1時間以上の場合は、h時間m分前 (0分でも略さない)
    1分前以上の場合は、m分前
    それ未満の場合は、1分未満前

    Args:
        dt (datetime.datetime): 最終プレイ日時(UTC)
        lang (str, optional): 言語("ja" or "en")。デフォルトは"ja"。

    Returns:
        str: フォーマットされた文字列。
    """
    if not dt:
        return ""
    
    # タイムゾーンの調整
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    
    now = datetime.datetime.now(datetime.timezone.utc)
    diff = now - dt
    
    # 負の差分（未来の日時）の場合は「1分未満前」とする
    if diff.total_seconds() < 0:
        if lang == "ja":
            return "1分未満前"
        else:
            return "less than 1 minute ago"
            
    days = diff.days
    hours = diff.seconds // 3600
    minutes = (diff.seconds % 3600) // 60
    
    if days >= 1:
        if lang == "ja":
            return f"{days}日{hours}時間前"
        else:
            day_str = "day" if days == 1 else "days"
            hour_str = "hour" if hours == 1 else "hours"
            return f"{days} {day_str} {hours} {hour_str} ago"
    elif hours >= 1:
        if lang == "ja":
            return f"{hours}時間{minutes}分前"
        else:
            hour_str = "hour" if hours == 1 else "hours"
            min_str = "minute" if minutes == 1 else "minutes"
            return f"{hours} {hour_str} {minutes} {min_str} ago"
    elif minutes >= 1:
        if lang == "ja":
            return f"{minutes}分前"
        else:
            min_str = "minute" if minutes == 1 else "minutes"
            return f"{minutes} {min_str} ago"
    else:
        if lang == "ja":
            return "1分未満前"
        else:
            return "less than 1 minute ago"


# セレクトメニューでキャラクターをレアリティ別に分類する
# ゲームから削除されていて、キャラクター一覧（brawlers テーブル）に無いキャラ: (英語名, 日本語名, レア度)。
# バズ・ライトイヤーは期間限定のコラボキャラで、過去のバトル履歴には残っている。値は brawl_service の Brawler.get_brawler_info と同じ
REMOVED_BRAWLERS: dict[int, tuple[str, str, int]] = {16000088: ("BUZZ-LIGHTYEAR", "バズ・ライトイヤー", 6)}


def removed_brawler_name(brawler_id: int, lang: str) -> str | None:
    """削除済みのキャラの名前。該当しなければ None。"""
    removed = REMOVED_BRAWLERS.get(brawler_id)
    return (removed[1] if lang == "ja" else removed[0]) if removed else None


BRAWLER_RARITY_LABELS_JA = {
    1: "ノーマル",
    2: "レア",
    3: "スーパーレア",
    4: "ハイパーレア",
    5: "ウルトラレア",
    6: "レジェンドレア",
    7: "ウルトラレジェンドレア",
}
BRAWLER_RARITY_LABELS_EN = {
    1: "Normal",
    2: "Rare",
    3: "Super Rare",
    4: "Epic",
    5: "Mythic",
    6: "Legendary",
    7: "Ultra Legendary",
}


def group_brawlers_by_rarity(brawlers: list[Any], lang: str) -> tuple[list[dict[str, Any]], list[Any]]:
    """キャラクターをレアリティ別にまとめ、セレクトメニューのoptgroup用データにする。

    Returns:
        tuple: (レアリティ別グループのリスト, レアリティ未設定のキャラクターのリスト)
    """
    rarity_labels = BRAWLER_RARITY_LABELS_JA if lang == "ja" else BRAWLER_RARITY_LABELS_EN
    uncategorized = [brawler for brawler in brawlers if not getattr(brawler, "rarity", None)]
    categorized = [brawler for brawler in brawlers if getattr(brawler, "rarity", None)]
    categorized.sort(key=lambda brawler: (brawler.rarity, brawler.id))
    uncategorized.sort(key=lambda brawler: brawler.id)

    groups: list[dict[str, Any]] = []
    current_rarity = None
    current_brawlers: list[Any] = []
    for brawler in categorized:
        if current_rarity is not None and brawler.rarity != current_rarity:
            groups.append({
                "rarity": current_rarity,
                "label": rarity_labels.get(current_rarity, str(current_rarity)),
                "brawlers": current_brawlers,
            })
            current_brawlers = []
        current_rarity = brawler.rarity
        current_brawlers.append(brawler)
    if current_rarity is not None:
        groups.append({
            "rarity": current_rarity,
            "label": rarity_labels.get(current_rarity, str(current_rarity)),
            "brawlers": current_brawlers,
        })
    return groups, uncategorized


# Tier表型表示(左にブロックを置く表示)用の、キャラクターのグループ分け
# 日本語の行見出し。カタカナの各行の範囲 (濁音・半濁音・小書き文字を含む) と見出しの対応
_KANA_ROW_RANGES: list[tuple[str, str, str]] = [
    ("ァ", "オ", "あ"), # ァ〜オ
    ("カ", "ゴ", "か"), # カ〜ゴ
    ("サ", "ゾ", "さ"), # サ〜ゾ
    ("タ", "ド", "た"), # タ〜ド
    ("ナ", "ノ", "な"), # ナ〜ノ
    ("ハ", "ポ", "は"), # ハ〜ポ
    ("マ", "モ", "ま"), # マ〜モ
    ("ャ", "ヨ", "や"), # ャ〜ヨ
    ("ラ", "ロ", "ら"), # ラ〜ロ
    ("ヮ", "ン", "わ"), # ヮ〜ン
]
_NAME_INDEX_ORDER_JA = ["#"] + [label for _, _, label in _KANA_ROW_RANGES]


def _normalize_ja_name_for_sort(name: str) -> str:
    """名前順の比較用に、ひらがなをカタカナへ揃え、「ヴ」を「ウ」として扱う。"""
    kana = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in name)
    return kana.replace("ヴ", "ウ")


def get_brawler_name_index_label(name: str, lang: str) -> str:
    """名前順のブロック見出しを返す。日本語は「あ」「か」などの行、英語は頭文字。それ以外は「#」。"""
    if not name:
        return "#"
    if lang == "ja":
        first = _normalize_ja_name_for_sort(name)[0]
        for start, end, label in _KANA_ROW_RANGES:
            if start <= first <= end:
                return label
        return "#"
    first = name[0].upper()
    return first if "A" <= first <= "Z" else "#"


def brawler_name_sort_key(name: str, lang: str) -> tuple[int, str]:
    """名前順の並び替えキー。ブロック見出しの順 (「#」が先頭) と、ブロック内の名前順を両立させる。"""
    label = get_brawler_name_index_label(name, lang)
    if lang == "ja":
        return (_NAME_INDEX_ORDER_JA.index(label), _normalize_ja_name_for_sort(name or ""))
    return (0 if label == "#" else 1, (name or "").casefold())


def get_brawler_display_name(brawler: Any, lang: str) -> str:
    """表示言語に合わせたキャラクター名を返す (日本語名がなければ英語名)。"""
    name_ja = getattr(brawler, "name_ja", None)
    return (name_ja if lang == "ja" and name_ja else getattr(brawler, "name_en", None)) or ""


def build_brawler_tier_groups(brawlers: list[Any], sort: str | None, lang: str) -> list[dict[str, Any]] | None:
    """並び替え済みのキャラクターを、Tier表型表示のブロック単位にまとめる。

    Args:
        brawlers (list[Any]): 並び替え済みのキャラクター。rank_grade / rarity / name_ja / name_en を参照する。
        sort (str | None): 並び順。None (スコア順), "name", "class", "rarity_asc", "rarity_desc" の場合のみブロック分けする。
        lang (str): 表示言語。

    Returns:
        list[dict[str, Any]] | None: ブロックのリスト。各ブロックは label (見出し文字), label_class (ブロックのクラス),
            title (ブロックの説明), brawlers を持つ。ブロック分けしない並び順の場合はNone。
    """
    if not sort:
        key_func = lambda b: getattr(b, "rank_grade", None)
        make_group = lambda key: {"label": key, "label_class": f"brawler-card__rank-grade--{key}", "title": key}
    elif sort == "class":
        from app.services.brawler_classes import class_name
        key_func = lambda b: b.class_id
        make_group = lambda key: {
            "label": "" if key else "?",
            "label_class": "tier-rank-label--index",
            "title": class_name(key, lang),
            "icon": f"/static/images/class/{key}.png" if key else None,
        }
    elif sort == "name":
        key_func = lambda b: get_brawler_name_index_label(get_brawler_display_name(b, lang), lang)
        make_group = lambda key: {"label": key, "label_class": "tier-rank-label--index", "title": key}
    elif sort in ("rarity_asc", "rarity_desc"):
        rarity_labels = BRAWLER_RARITY_LABELS_JA if lang == "ja" else BRAWLER_RARITY_LABELS_EN
        key_func = lambda b: getattr(b, "rarity", None)
        make_group = lambda key: {
            "label": "",
            "label_class": f"tier-rank-label--rarity tier-rank-label--rarity-{key or 0}",
            "title": rarity_labels.get(key, ""),
        }
    else:
        return None

    groups: list[dict[str, Any]] = []
    for brawler in brawlers:
        key = key_func(brawler)
        if not groups or groups[-1]["key"] != key:
            groups.append({"key": key, **make_group(key), "brawlers": []})
        groups[-1]["brawlers"].append(brawler)
    return groups


BRAWLER_RANK_NAMES = {
    "ja": ("", "ウッド", "ブロンズ", "シルバー", "ゴールド", "トップランカー1", "トップランカー2", "トップランカー3+"),
    "en": ("", "Wood", "Bronze", "Silver", "Gold", "Prestige 1", "Prestige 2", "Prestige 3+"),
}


def profile_brawler_groups(
    brawlers: list[Any], sort: str, lang: str, ratings: dict[str, Any] | None = None, rate_metric: str | None = None
) -> list[dict]:
    """並び替え済みのプロフィール用カードを、見出しごとに分ける。評価順（sort="rating"）のときは ratings と rate_metric を渡す。"""
    from itertools import groupby

    if sort in ("name", "class", "rarity_asc", "rarity_desc"):
        groups = build_brawler_tier_groups(brawlers, sort, lang) or []
        if sort.startswith("rarity"):
            for group in groups:
                group["rarity"] = group["key"] or 0
                group["title"] = group["title"] or ("未設定" if lang == "ja" else "Unassigned")
        return groups

    ja = lang == "ja"

    if sort == "rating" and ratings:
        def grade_heading(b):
            rating = ratings["brawlers"].get(b.id)
            if rating is None:
                return "集計中" if ja else "Pending", ""
            if rating[rate_metric]["percent"] is None:
                return "評価なし" if ja else "Unrated", ""
            return rating[rate_metric]["grade"], rating[rate_metric]["grade_class"]

        return [
            {"label": label, "title": label, "icon": None, "grade_class": css, "brawlers": list(cards)}
            for (label, css), cards in groupby(brawlers, grade_heading)
        ]

    def heading(b):
        if sort in ("trophies", "highest_trophies"):
            start = getattr(b, sort) // 250 * 250
            label = f"{start:,}–{start + 249:,}"
            return label, label, None
        if sort == "rank":
            rank = b.acc_rank
            return "", BRAWLER_RANK_NAMES[lang][rank], f"/static/images/rank/{rank}.png"
        if sort == "power":
            return "", f"パワー{b.power}" if ja else f"Power {b.power}", None
        if sort == "mastery":
            tier = ((b.mastery_rank or 0) + 2) // 3
            names = ("未到達", "ブロンズ", "シルバー", "ゴールド") if ja else ("Unranked", "Bronze", "Silver", "Gold")
            icon = ("mastery/0", "ui/mastery_bronze", "ui/mastery_silver", "ui/mastery_gold")[tier]
            return "", names[tier], f"/static/images/{icon}.png"
        return "", "", None

    return [
        {"label": label, "title": title, "icon": icon, "brawlers": list(cards)}
        for (label, title, icon), cards in groupby(brawlers, heading)
    ]
