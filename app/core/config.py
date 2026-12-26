# app/core/config.py
import datetime
import os
import secrets
from dotenv import load_dotenv
from pathlib import Path

# main.py から uvicorn で起動する場合、カレントディレクトリはプロジェクトルートになる想定
# .env ファイルのパスをプロジェクトルートからの相対パスで指定
# この config.py は app/core/ にあるので、2つ上の階層がプロジェクトルート
env_path = Path(__file__).resolve().parent.parent.parent / '.env'

# .env ファイルが存在すれば読み込む
if env_path.exists():
    load_dotenv(dotenv_path=env_path)
    print(f"環境変数ファイルをロードしました: {env_path}") # デバッグ用
else:
    # .envファイルが見つからない場合の警告 (本番環境ではサーバーの環境変数が使われることを想定)
    print(f"警告: .env ファイルが見つかりませんでした: {env_path}")

class Settings:
    BRAWL_TOKEN: str | None = os.getenv("BRAWL_TOKEN")
    REVENUECAT_WEBHOOK_AUTH: str | None = os.getenv("REVENUECAT_WEBHOOK_AUTH", None)
    
    # セッション管理用のシークレットキーを追加
    SESSION_SECRET_KEY: str = os.getenv("SESSION_SECRET_KEY", secrets.token_hex(32)) # 環境変数になければランダム生成
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper() # 環境変数からログレベルを読み込み、デフォルトはINFO、大文字に統一
    
    # ログをローテーションするかどうか (本番環境では内部ではやらないのでオフ)
    TIMEDROTATING: bool = bool(os.getenv("TIMEDROTATING", False))
    
    # Redis設定を追加
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", 6379))
    REDIS_PASSWORD: str | None = os.getenv("REDIS_PASSWORD", None)
    REDIS_DB: int = int(os.getenv("REDIS_DB", 0))
    
    # PostgreSQL設定を追加
    DB_HOST: str = os.getenv("DB_HOST", "localhost")
    DB_PORT: int = int(os.getenv("DB_PORT", 5432))
    DB_USER: str = os.getenv("DB_USER", "brawl_insights_user")
    DB_PASSWORD: str = os.getenv("DB_PASSWORD", None)
    DB_NAME: str = os.getenv("DB_NAME", "brawl_insights_db")
    # Webアプリ1プロセスあたりのDBコネクションプール。全サーバー・全プロセスの max の合計を
    # PostgreSQL の max_connections (本番: 200) より十分小さく保つこと (psql やバックアップ用の枠も残す)
    DB_POOL_MIN_SIZE: int = int(os.getenv("DB_POOL_MIN_SIZE", 2))
    DB_POOL_MAX_SIZE: int = int(os.getenv("DB_POOL_MAX_SIZE", 12))
    # リクエスト処理中にプールの空きを待つ最大秒数。超えたら 503 を返す
    DB_POOL_ACQUIRE_TIMEOUT: float = float(os.getenv("DB_POOL_ACQUIRE_TIMEOUT", 10))
    HOME_IP: str | None = os.getenv("HOME_IP")
    
    # セッションクッキーをHTTPS経由でのみ送信するかどうか
    SESSION_HTTPS_ONLY: bool = bool(os.getenv("SESSION_HTTPS_ONLY", False))
    
    # Googleアナリティクス設定
    GA_MEASUREMENT_ID: str | None = os.getenv("GA_MEASUREMENT_ID", None)

    # マルチサーバー・クラスタの設定
    SERVER_NAME: str = os.getenv("SERVER_NAME", "Main")
    # CLUSTER_NODES は '["http://ip:port", ...]' 形式のJSON文字列を想定
    CLUSTER_NODES: list[str] = []
    _cluster_nodes_raw: str | None = os.getenv("CLUSTER_NODES")
    
    # 内部通信用シークレットキー
    INTERNAL_API_SECRET: str | None = os.getenv("INTERNAL_API_SECRET")

    # バトル履歴の保存期間（月数）。未設定時は本番デフォルト（4ヶ月）
    DEFAULT_BATTLE_LOG_RETENTION_MONTHS: int = int(os.getenv("DEFAULT_BATTLE_LOG_RETENTION_MONTHS", 4))
    # アーカイブバトル履歴の保存期間（月数）。未設定時は本番デフォルト（12ヶ月）
    ARCHIVE_RETENTION_MONTHS: int = int(os.getenv("ARCHIVE_RETENTION_MONTHS", 12))

    # [この部分は公開用リポジトリでは非公開にされています]

    # キャラクターごとの評価のうち、現在トロフィーの評価を出すか。シーズンリセットの復活などで値が信頼できない間は "false" で隠す
    BRAWLER_CURRENT_RATING_ENABLED: bool = str(os.getenv("BRAWLER_CURRENT_RATING_ENABLED", "true")).strip().lower() not in (
        "0", "false", "no", "off",
    )

    # Web版の計測スクリプト遮断時に高負荷APIを拒否する。障害時は "false" で解除。
    ADBLOCK_GATE_ENABLED: bool = str(os.getenv("ADBLOCK_GATE_ENABLED", "true")).strip().lower() not in (
        "0", "false", "no", "off",
    )

    # プッシュ通知。Web Push は VAPID の鍵（base64url。秘密鍵は32バイトの生の値）、
    # アプリは FCM HTTP v1（サービスアカウントの鍵の JSON ファイルのパス）。どちらも未設定ならその送り先には送らない
    VAPID_PUBLIC_KEY: str | None = os.getenv("VAPID_PUBLIC_KEY") or None
    VAPID_PRIVATE_KEY: str | None = os.getenv("VAPID_PRIVATE_KEY") or None
    VAPID_SUBJECT: str = os.getenv("VAPID_SUBJECT", "https://brawlinsights.com")
    FCM_SERVICE_ACCOUNT_FILE: str | None = os.getenv("FCM_SERVICE_ACCOUNT_FILE") or None

    # アップロードした画像（media_storage.py）。保存するのは親サーバーだけで、Nginx がアップロードの URL を親に送り、
    # /media/ を親のディスクから直接配る。MEDIA_STORAGE は未設定なら子サーバー（SERVER_NAME が Child-…）以外で有効
    MEDIA_DIR: Path = Path(os.getenv("MEDIA_DIR") or Path(__file__).resolve().parent.parent.parent / "media")
    MEDIA_STORAGE_ENABLED: bool = (
        str(os.getenv("MEDIA_STORAGE")).strip().lower() in ("1", "true", "yes", "on")
        if os.getenv("MEDIA_STORAGE")
        else not os.getenv("SERVER_NAME", "Main").lower().startswith("child")
    )
    # 公開しない画像（フィードバックの添付）。Nginx は直接配らず、アプリが権限を確かめてから返す。
    # MEDIA_ACCEL_REDIRECT がオンなら X-Accel-Redirect で Nginx の internal の location（/_media_private/）に渡す
    # （子のアプリが受けても、親の Nginx が親のディスクから返せる）。未設定なら SERVER_NAME のある本番だけオン
    MEDIA_PRIVATE_DIR: Path = Path(
        os.getenv("MEDIA_PRIVATE_DIR") or Path(__file__).resolve().parent.parent.parent / "media_private"
    )
    MEDIA_ACCEL_REDIRECT: bool = (
        str(os.getenv("MEDIA_ACCEL_REDIRECT")).strip().lower() in ("1", "true", "yes", "on")
        if os.getenv("MEDIA_ACCEL_REDIRECT")
        else bool(os.getenv("SERVER_NAME"))
    )

    def __init__(self):
        if self._cluster_nodes_raw:
            try:
                import json
                self.CLUSTER_NODES = json.loads(self._cluster_nodes_raw)
            except Exception:
                self.CLUSTER_NODES = []
        if self.BRAWL_TOKEN is None:
            # 起動時にBRAWL_TOKENがない場合はエラーログを出し、プログラムの実行に影響が出ることを警告
            # main.py の logger が初期化された後にこのファイルが import されることを想定
            try:
                from app.core.logger import logger # 遅延インポート
                logger.critical("環境変数 BRAWL_TOKEN が設定されていません。API関連の機能が正しく動作しません")
            except ImportError:
                print("CRITICAL: 環境変数 BRAWL_TOKEN が設定されていません。API関連の機能が正しく動作しません (logger未初期化)")
                
        # SESSION_SECRET_KEY がデフォルト値で生成された場合に警告を出す (開発時のみ)
        if self.SESSION_SECRET_KEY == secrets.token_hex(32) and not os.getenv("SESSION_SECRET_KEY"):
            try:
                from app.core.logger import logger # 遅延インポート
                logger.warning("環境変数 SESSION_SECRET_KEY が設定されていません。開発用に一時的なキーを生成しましたが、本番環境では必ず固定のキーを設定してください")
            except ImportError:
                print("WARNING: 環境変数 SESSION_SECRET_KEY が設定されていません。開発用に一時的なキーを生成しましたが、本番環境では必ず固定のキーを設定してください (logger未初期化)")

settings = Settings()

# これで、他のファイルからは from app.core.config import settings でアクセスできます。
# 例: settings.BRAWL_TOKEN