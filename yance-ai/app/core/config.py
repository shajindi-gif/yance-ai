from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "yance.ai API"
    app_env: Literal["development", "test", "eval", "staging", "production"] = "development"
    app_version: str = "0.1.0"
    b1_material_pack_manifest: str = ""
    b1_material_pack_sales_enabled: bool = False
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:3000"

    database_url: str = "postgresql+psycopg://yance:yance_dev_password@db:5432/yance_dev"
    db_pool_size: int = 10
    db_max_overflow: int = 20

    jwt_secret: str = "change-me-in-production-at-least-32-characters"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    bootstrap_token: str = "change-bootstrap-token"
    tenant_provisioning_token: str = "change-tenant-provisioning-token"
    api_key_pepper: str = "change-api-key-pepper-at-least-32-characters"

    oss_endpoint: str = ""
    oss_internal_endpoint: str = ""
    oss_bucket: str = ""
    oss_access_key_id: str = ""
    oss_access_key_secret: str = ""
    oss_presign_expire_seconds: int = 900
    document_upload_max_bytes: int = 25 * 1024 * 1024
    document_extracted_text_max_chars: int = 2_000_000
    document_archive_max_entries: int = 10_000
    document_archive_max_uncompressed_bytes: int = 100 * 1024 * 1024
    document_archive_max_compression_ratio: int = 100
    document_workbook_max_rows: int = 25_000
    document_workbook_max_cells: int = 250_000
    document_chunk_size_chars: int = 1_600
    document_chunk_overlap_chars: int = 200
    document_ingestion_lease_seconds: int = 300
    document_ingestion_max_attempts: int = 3
    document_ocr_enabled: bool = False
    document_ocr_provider: Literal["tesseract"] = "tesseract"
    document_ocr_languages: str = "chi_sim+eng"
    document_ocr_max_pages: int = 40
    document_ocr_dpi: int = 200
    document_ocr_max_pixels_per_page: int = 25_000_000
    document_ocr_page_timeout_seconds: float = 30.0
    document_url_import_enabled: bool = True
    document_url_max_redirects: int = 3
    document_url_connect_timeout_seconds: float = 5.0
    document_url_read_timeout_seconds: float = 15.0
    document_url_total_timeout_seconds: float = 30.0

    # ------------------------------------------------------------------ #
    # Continuous policy collection (docs/policy-collection-runbook.md)
    # Every switch defaults to the safe/OFF position: enabling collection is an
    # explicit production decision, never a side effect of a deploy.
    # ------------------------------------------------------------------ #
    policy_collection_enabled: bool = False
    policy_collection_catalog_dir: str = "config/policy_sources"
    policy_collection_raw_dir: str = ""  # empty -> <app>/crawler_output/policy_raw
    policy_collection_user_agent: str = "YancePolicyCollector/3.0 (+https://yance.ai)"
    policy_collection_max_pages_per_source: int = 3
    policy_collection_max_items_per_source: int = 20
    policy_collection_max_detail_bytes: int = 5_000_000
    policy_collection_max_attachment_bytes: int = 25_000_000
    policy_collection_max_attachments_per_doc: int = 12
    policy_collection_min_host_interval_seconds: float = 2.0
    policy_collection_request_timeout_seconds: float = 30.0
    policy_collection_max_retries: int = 2
    policy_collection_respect_robots: bool = True
    policy_collection_run_timeout_seconds: int = 900
    policy_collection_source_failure_pause_threshold: int = 5
    # Budget guards: the deterministic pipeline needs no LLM; this only caps the
    # optional classification/embedding stage.
    policy_collection_llm_enabled: bool = False
    policy_collection_daily_model_budget_calls: int = 0
    policy_collection_attachment_parse_enabled: bool = True
    # Global kill switch: True stops every scheduled queue (backfill + incremental)
    # without touching the website. Sources stay readable/searchable.
    policy_collection_paused: bool = False
    # A file-based pause flag, checked on every cycle.  The env switch needs a
    # process restart; this one takes effect within one cycle and is what
    # ``cli.py pause --global`` writes, so an operator can stop downloads without
    # redeploying anything.
    policy_collection_pause_flag_path: str = ""  # empty -> <raw_dir>/PAUSED
    # Storage guard: stop *new* downloads when free space drops below this, so a
    # full disk can never take down login/payment/report services.
    policy_collection_min_free_disk_mb: int = 2048
    policy_collection_backfill_pages_per_batch: int = 3
    policy_collection_backfill_docs_per_batch: int = 15
    policy_collection_backfill_window_seconds: int = 900
    # How many consecutive "page answered 200 but yielded no candidates" rounds a
    # source may repeat before its cursor is parked for manual review.  Without a
    # limit the same page is re-read every cycle forever, which looks like activity
    # in the logs and hides the fact that history is stuck behind a broken selector.
    policy_collection_gap_streak_limit: int = 3
    # Yield control (2026-11-17). A single misbehaving source must not be able to
    # own the whole backfill queue: one national column that "paginates" forever
    # burned 1380 batches in 7 days while 89 other sources were starved.
    # What a source may spend per day before the queue moves on to somebody else.
    policy_collection_source_daily_batch_quota: int = 24
    # A list page that keeps answering with the *same* links is not pagination, it
    # is the server ignoring the page number. Two identical screens in a row is
    # already conclusive; the cursor is then parked instead of walked to page 6000.
    policy_collection_list_repeat_limit: int = 2
    # Consecutive batches that neither add nor change a document park the cursor
    # for review instead of being retried forever.
    policy_collection_no_progress_batch_limit: int = 8
    # Exponential backoff for failing sources: interval * 2^(failures-1), capped.
    policy_collection_failure_backoff_base_minutes: float = 30.0
    policy_collection_failure_backoff_max_hours: float = 12.0
    # Auto-paused sources are still probed once a day: a network fault or a moved
    # entry URL is exactly the kind of thing that fixes itself, and a source that
    # is never retried can never come back.
    policy_collection_paused_probe_interval_hours: float = 24.0
    # Attachment storage is content addressed under this folder; must be on the
    # persistent volume, never inside a container's tmp layer.
    policy_collection_attachment_dir: str = ""
    # DEV ONLY, comma separated CIDRs. On a laptop whose DNS is taken over by a
    # local TUN/fake-IP proxy (Clash & co.) every hostname resolves into
    # 198.18.0.0/15, which the SSRF guard must otherwise reject. Leave empty in
    # production: it weakens the guard to make local download tests possible.
    policy_collection_dns_proxy_cidrs: str = ""

    # Long-running scheduler (incremental queue). One cycle = every source whose
    # own interval elapsed; a cycle never outlives its budget.
    policy_collection_scheduler_interval_seconds: int = 300
    policy_collection_scheduler_cycle_seconds: int = 600
    policy_collection_scheduler_max_sources_per_cycle: int = 12
    # Low-frequency re-check of archives that were already declared exhausted:
    # conditional requests make this cheap and it is how a page added years later
    # is discovered without re-downloading the archive.
    policy_collection_recheck_interval_hours: float = 168.0
    policy_collection_alert_failure_threshold: int = 4
    policy_collection_alert_stale_hours: float = 72.0
    policy_collection_alerts_json_path: str = ""

    malware_scan_mode: Literal["disabled", "optional", "required"] = "disabled"
    clamd_host: str = ""
    clamd_port: int = 3310
    clamd_timeout_seconds: float = 15.0

    llm_default_provider: str = "mock"
    llm_task_routes: str = "{}"
    workspace_ask_enabled: bool = False
    qwen_api_key: str = ""
    qwen_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str = ""

    # Workers AI Embedding
    workers_ai_api_key: str = ""
    workers_ai_base_url: str = (
        "https://api.cloudflare.com/client/v4/accounts/9620a910f114a4ee7a5c45ef2d2b3bbd/ai/v1"
    )
    embedding_model: str = "@cf/baai/bge-large-en-v1.5"

    payment_ops_user_id: str = ""
    order_payment_ttl_minutes: int = Field(default=30, ge=1, le=1440)

    # Stripe (legacy)
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_id: str = ""

    demo_features_enabled: bool = False
    eval_dataset_root: str = "evals/datasets"

    # Alipay 电脑网站支付
    alipay_app_id: str = ""
    alipay_seller_id: str = ""
    alipay_private_key: str = ""  # 应用私钥（PEM格式，一行，\n替换为真实换行）
    alipay_public_key: str = ""  # 支付宝公钥
    alipay_notify_url: str = "https://yance.ai/api/v1/payments/alipay/notify"
    alipay_return_url: str = "https://yance.ai/success"
    alipay_gateway: str = "https://openapi.alipay.com/gateway.do"
    alipay_sandbox: bool = False  # True=沙箱环境

    # 微信支付 APIv3（直连商户，Native 扫码；复用已验证商户，独立回调域名）
    wxpay_mode: str = "direct"  # direct | partner
    wxpay_mch_id: str = ""
    wxpay_app_id: str = ""
    wxpay_serial_no: str = ""  # 商户 API 证书序列号
    wxpay_private_key: str = ""  # apiclient_key.pem 内容（单行，\n 表示换行）
    wxpay_apiv3_key: str = ""  # 32 位 APIv3 密钥
    wxpay_refund_notify_url: str = "https://yance.ai/api/v1/payments/wechat/refund-notify"
    wxpay_notify_url: str = "https://api.yance.ai/api/v1/payments/wechat/notify"
    wxpay_gateway: str = "https://api.mch.weixin.qq.com"
    # 微信支付公钥模式（新商户无平台证书）
    wxpay_pubkey_id: str = ""  # PUB_KEY_ID_xxx
    wxpay_pubkey: str = ""  # 微信支付公钥 PEM（单行，\n 表示换行）
    # 服务商模式字段（direct 模式留空）
    wxpay_sp_mch_id: str = ""
    wxpay_sp_app_id: str = ""
    wxpay_sub_mch_id: str = ""

    # 公司对公账户（银行转账）
    company_name: str = ""
    company_tax_id: str = ""
    company_bank_name: str = ""
    company_bank_account: str = ""

    # SMS is explicitly disabled until a reviewed release and delivery acceptance.
    sms_enabled: bool = False
    tencent_sms_secret_id: str = ""
    tencent_sms_secret_key: str = ""
    tencent_sms_app_id: str = ""
    tencent_sms_sign_name: str = ""
    tencent_sms_template_id: str = ""
    tencent_sms_region: str = "ap-guangzhou"
    sms_daily_limit: int = Field(default=100, ge=1, le=10000)

    # 事务邮件：截止日 T-7/T-3/T-1 强触达 + 登录验证码；未配置则仅站内通知/接口503
    # email_provider: resend | smtp（腾讯企业邮箱等 SMTP 通道）
    email_provider: str = "resend"
    resend_api_key: str = ""
    email_from: str = "衍策引擎AI <notify@yance.ai>"
    email_enabled: bool = False  # 显式开关，配置密钥后打开
    smtp_host: str = "smtp.exmail.qq.com"
    smtp_port: int = 465
    smtp_user: str = ""  # 发信邮箱（须与登录账号一致）
    smtp_password: str = ""  # 客户端专用授权密码，非网页登录密码

    log_level: str = "INFO"
    agent_log_prompts: bool = False
    agent_worker_poll_seconds: float = 1.0
    agent_lease_seconds: int = 180
    llm_daily_call_limit: int = Field(default=100, ge=1)
    llm_daily_output_token_limit: int = Field(default=60000, ge=1)
    llm_max_output_tokens: int = Field(default=6000, ge=1)
    llm_max_input_bytes: int = Field(default=64000, ge=1)
    agent_max_retries: int = 2
    agent_run_timeout_seconds: float = 120.0
    trusted_proxy_count: int = 1
    forwarded_allow_ips: str = "127.0.0.1"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.app_env == "production":
            if self.demo_features_enabled:
                raise ValueError("Demo features must be disabled in production")
            bad = {
                name: len(value.strip()) < minimum or value.lower().startswith(("change-", "replace", "example"))
                for name, value, minimum in (
                    ("jwt_secret", self.jwt_secret, 32),
                    ("bootstrap_token", self.bootstrap_token, 24),
                    ("tenant_provisioning_token", self.tenant_provisioning_token, 24),
                    ("api_key_pepper", self.api_key_pepper, 32),
                )
            }
            invalid = [name for name, value in bad.items() if value]
            if invalid:
                raise ValueError(f"Production secrets must be replaced: {', '.join(invalid)}")
            if "*" in self.forwarded_allow_ips:
                raise ValueError("Production FORWARDED_ALLOW_IPS must list trusted proxies explicitly")
            if not 0 < self.agent_run_timeout_seconds < self.agent_lease_seconds:
                raise ValueError("Agent run timeout must be positive and shorter than its lease")
            if self.malware_scan_mode != "required":
                raise ValueError("Production document ingestion requires MALWARE_SCAN_MODE=required")
            if not self.clamd_host:
                raise ValueError("Production document ingestion requires CLAMD_HOST")
            if not self.document_ocr_enabled:
                raise ValueError("Production document ingestion requires DOCUMENT_OCR_ENABLED=true")
            # The API runs in a container behind a separate proxy hop, so the
            # peer is never loopback. With the loopback default every request
            # appears to come from the proxy and per-IP limits become global.
            proxies = {item.strip() for item in self.forwarded_allow_ips.split(",") if item.strip()}
            if not proxies or proxies <= {"127.0.0.1", "::1", "localhost"}:
                raise ValueError(
                    "Production FORWARDED_ALLOW_IPS must list the reverse proxy's address or subnet"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
