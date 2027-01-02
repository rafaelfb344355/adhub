"""Modelo de dados multi-tenant baseado em Workspaces.

Tenant = workspace. Toda tabela com dados de negócio carrega workspace_id e
todas as consultas a filtram (camada de repositórios). No PostgreSQL, essas
tabelas também têm Row-Level Security (database/rls.py) como segunda barreira.

  users ──< workspace_members >── workspaces ──< datasets ──< campaigns ──< campaign_metrics
                                       │
                                       ├──< workspace_invitations
                                       ├──< model_results
                                       └──< chat_sessions ──< chat_messages
"""
import secrets
from datetime import date, datetime, timezone

from sqlalchemy import (JSON, BigInteger, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.connection import Base

WORKSPACE_ROLES = ("owner", "admin", "member")
WORKSPACE_KINDS = ("personal", "shared")
INVITE_STATUSES = ("pending", "accepted", "declined", "revoked")
BigId = BigInteger().with_variant(Integer, "sqlite")


def _now():
    return datetime.now(timezone.utc)


def _first_session_version():
    return secrets.randbelow(2**30) + 1


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    company: Mapped[str | None] = mapped_column(String(120))
    password_hash: Mapped[str | None] = mapped_column(String(255))          # nulo para contas só-Entra
    entra_oid: Mapped[str | None] = mapped_column(String(64), unique=True)  # futuro: Microsoft Entra ID
    is_active: Mapped[bool] = mapped_column(default=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Sobe a cada troca/redefinição de senha: sessões com versão antiga deixam de valer.
    # Começa em valor aleatório: o SQLite reaproveita o id de conta excluída, e uma sessão esquecida
    # dela não pode valer para a próxima pessoa. Contas antigas seguem com o valor que já tinham.
    session_version: Mapped[int] = mapped_column(Integer, default=_first_session_version, server_default="0")
    theme: Mapped[str | None] = mapped_column(String(10))          # dark | light | NULL (segue o aparelho)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    memberships: Mapped[list["WorkspaceMember"]] = relationship(back_populates="user", foreign_keys="WorkspaceMember.user_id")


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(280))
    kind: Mapped[str] = mapped_column(String(10))                   # personal | shared
    base_currency: Mapped[str] = mapped_column(String(3), default="BRL", server_default="BRL")  # moeda dos relatórios
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    members: Mapped[list["WorkspaceMember"]] = relationship(back_populates="workspace", cascade="all, delete-orphan",
                                                            passive_deletes=True)
    __table_args__ = (CheckConstraint("kind in ('personal','shared')", name="ck_workspace_kind"),)


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))                   # owner | admin | member
    invited_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    workspace: Mapped[Workspace] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships", foreign_keys=[user_id])
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_member"),
                      CheckConstraint("role in ('owner','admin','member')", name="ck_member_role"),
                      Index("ix_member_ws", "workspace_id"))


class WorkspaceInvitation(Base):
    """Convite por e-mail. Aceito dentro do app pelo usuário com esse e-mail."""
    __tablename__ = "workspace_invitations"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    role: Mapped[str] = mapped_column(String(10))                   # admin | member
    invited_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(10), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    workspace: Mapped[Workspace] = relationship()
    __table_args__ = (CheckConstraint("role in ('admin','member')", name="ck_invite_role"),)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str | None] = mapped_column(String(255))
    ip: Mapped[str | None] = mapped_column(String(45))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (Index("ix_audit_ws_ts", "workspace_id", "ts"),)


class Dataset(Base):
    """Uma base importada (um arquivo). Apaga em cascata campanhas e métricas."""
    __tablename__ = "datasets"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    filename: Mapped[str] = mapped_column(String(255))
    file_format: Mapped[str] = mapped_column(String(10), default="")
    file_sha256: Mapped[str] = mapped_column(String(64))
    storage_path: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20))
    rows_total: Mapped[int] = mapped_column(default=0)
    rows_imported: Mapped[int] = mapped_column(default=0)
    rows_dropped: Mapped[int] = mapped_column(default=0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    currency_assumed: Mapped[bool] = mapped_column(default=True)
    is_demo: Mapped[bool] = mapped_column(default=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    report_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    uploader: Mapped[User | None] = relationship()
    __table_args__ = (Index("ix_dataset_ws_sha", "workspace_id", "file_sha256"),)


class Campaign(Base):
    """Campanha de uma base. Identificada pelo nome (se o arquivo tiver) + dimensões."""
    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(60))
    campaign_type: Mapped[str] = mapped_column(String(120))
    industry: Mapped[str] = mapped_column(String(120))
    country: Mapped[str] = mapped_column(String(120))
    name: Mapped[str | None] = mapped_column(String(120))
    product: Mapped[str | None] = mapped_column(String(120))        # produto/serviço, quando o arquivo informa
    __table_args__ = (Index("ix_campaign_ws_platform", "workspace_id", "platform"),)


class CampaignMetric(Base):
    """Métricas diárias de uma campanha. NULL = não informado (nunca zero implícito)."""
    __tablename__ = "campaign_metrics"
    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    date: Mapped[date] = mapped_column(Date)
    impressions: Mapped[float | None] = mapped_column(Float)
    clicks: Mapped[float | None] = mapped_column(Float)
    ad_spend: Mapped[float] = mapped_column(Float)
    conversions: Mapped[float | None] = mapped_column(Float)
    revenue: Mapped[float | None] = mapped_column(Float)
    # Opcionais para rentabilidade (NULL = o arquivo não trouxe; nunca tratado como zero)
    cogs: Mapped[float | None] = mapped_column(Float)              # custo dos produtos vendidos
    other_costs: Mapped[float | None] = mapped_column(Float)       # outros custos (frete, taxas...)
    new_customers: Mapped[float | None] = mapped_column(Float)     # novos clientes (para CAC)
    currency: Mapped[str | None] = mapped_column(String(3))        # moeda da linha (NULL = moeda da base)
    __table_args__ = (Index("ix_metric_ws_date", "workspace_id", "date"),)


class ModelResult(Base):
    """Resultado de modelo, versionado pela impressão digital dos dados do workspace."""
    __tablename__ = "model_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    model_type: Mapped[str] = mapped_column(String(40))
    params_hash: Mapped[str] = mapped_column(String(64))
    data_fingerprint: Mapped[str] = mapped_column(String(64))
    payload_json: Mapped[dict] = mapped_column(JSON)
    duration_ms: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (Index("ix_model_lookup", "workspace_id", "model_type", "params_hash", "data_fingerprint"),)


class ChatSession(Base):
    """Conversa com o agente: de um usuário, dentro de um workspace."""
    __tablename__ = "chat_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    messages: Mapped[list["ChatMessage"]] = relationship(back_populates="session", cascade="all, delete-orphan",
                                                         passive_deletes=True, order_by="ChatMessage.id")


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(12))
    content: Mapped[str] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(30))
    filters_json: Mapped[dict | None] = mapped_column(JSON)
    context_hash: Mapped[str | None] = mapped_column(String(64))
    verification_json: Mapped[dict | None] = mapped_column(JSON)
    notice: Mapped[str | None] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    session: Mapped[ChatSession] = relationship(back_populates="messages")


# Tabelas com dados de negócio: isoladas por workspace_id (app + RLS no PostgreSQL).
class ForecastRun(Base):
    """Registro de cada treino da previsão diária: modelo escolhido e desempenho no backtest."""
    __tablename__ = "forecast_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(String(20))           # ad_spend | revenue | conversions | new_customers
    horizon: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(30))
    mae: Mapped[float | None] = mapped_column(Float)
    rmse: Mapped[float | None] = mapped_column(Float)
    mape: Mapped[float | None] = mapped_column(Float)
    total_error_pct: Mapped[float | None] = mapped_column(Float)
    baseline_mae: Mapped[float | None] = mapped_column(Float)
    folds: Mapped[int] = mapped_column(Integer, default=0)
    history_days: Mapped[int] = mapped_column(Integer, default=0)
    filters_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AlertRule(Base):
    """Configuração de uma categoria de alerta no workspace (sem linha = padrão do código)."""
    __tablename__ = "alert_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(40))
    enabled: Mapped[bool] = mapped_column(default=True)
    threshold: Mapped[float | None] = mapped_column(Float)
    severity: Mapped[str | None] = mapped_column(String(10))       # low | medium | high | critical
    cooldown_hours: Mapped[int | None] = mapped_column(Integer)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    __table_args__ = (UniqueConstraint("workspace_id", "category", name="uq_alert_rule"),)


class Alert(Base):
    """Alerta persistido: problema (já aconteceu), risco (projeção) ou oportunidade.

    Um alerta aberto por (workspace, fingerprint): reavaliações atualizam o mesmo registro.
    Resolvido manualmente, só volta depois do cooldown; resolvido sozinho quando a condição some."""
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(12))                  # problem | risk | opportunity
    title: Mapped[str] = mapped_column(String(200))
    entity_type: Mapped[str] = mapped_column(String(20))           # account | platform | campaign
    entity: Mapped[str] = mapped_column(String(255))
    metric: Mapped[str] = mapped_column(String(40))
    current_value: Mapped[float | None] = mapped_column(Float)
    reference_value: Mapped[float | None] = mapped_column(Float)
    reference_label: Mapped[str | None] = mapped_column(String(120))
    impact: Mapped[float | None] = mapped_column(Float)            # na moeda do workspace, com sinal
    impact_text: Mapped[str | None] = mapped_column(String(255))
    currency: Mapped[str | None] = mapped_column(String(3))
    priority: Mapped[str] = mapped_column(String(10))
    confidence: Mapped[str | None] = mapped_column(String(10))     # alta | média | baixa (oportunidades e riscos)
    recommendation: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="open")   # open | resolved
    resolution: Mapped[str | None] = mapped_column(String(10))     # manual | auto
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_alert_ws_status", "workspace_id", "status"),
                      Index("ix_alert_ws_fp", "workspace_id", "fingerprint"))


class AlertRun(Base):
    """Última avaliação do motor por workspace (evita reprocessar a cada requisição)."""
    __tablename__ = "alert_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), unique=True)
    data_fingerprint: Mapped[str] = mapped_column(String(64))
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    auto_resolved: Mapped[int] = mapped_column(Integer, default=0)


class EmailLog(Base):
    """Registro de cada envio: aceito pelo provedor, falhou, ou só registrado (modo console)."""
    __tablename__ = "email_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(40))                   # verification | reset | invitation | alert | digest | test
    to_address: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(255))
    provider: Mapped[str] = mapped_column(String(20))               # acs | smtp | console | memory
    status: Mapped[str] = mapped_column(String(12))                 # accepted | failed | logged
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    provider_status: Mapped[str | None] = mapped_column(String(40)) # status devolvido pelo provedor (ex.: Succeeded)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


NOTIFY_CATEGORIES = ("critical_alerts", "losses", "opportunities", "drops", "periodic_report", "financial_summary", "forecasts")
NOTIFY_FREQUENCIES = ("immediate", "daily", "weekly", "monthly")


class NotificationSetting(Base):
    """Preferência de e-mail de um usuário em um workspace, por categoria."""
    __tablename__ = "notification_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(30))
    enabled: Mapped[bool] = mapped_column(default=False)
    frequency: Mapped[str] = mapped_column(String(10), default="daily")
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", "category", name="uq_notification_setting"),)


class CustomPlatform(Base):
    """Plataforma cadastrada pelo workspace (além das nativas de services/platforms.py)."""
    __tablename__ = "custom_platforms"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(20), default="other")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_custom_platform"),)


class PlatformAlias(Base):
    """Apelido do workspace: texto da planilha (normalizado) -> nome da plataforma."""
    __tablename__ = "platform_aliases"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    alias: Mapped[str] = mapped_column(String(120))
    platform: Mapped[str] = mapped_column(String(60))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (UniqueConstraint("workspace_id", "alias", name="uq_platform_alias"),)


class ExchangeRate(Base):
    """Cotação informada pelo workspace: 1 unidade de `currency` = `rate` na moeda principal, a partir de valid_from."""
    __tablename__ = "exchange_rates"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    currency: Mapped[str] = mapped_column(String(3))
    rate: Mapped[float] = mapped_column(Float)
    valid_from: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(120))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (UniqueConstraint("workspace_id", "currency", "valid_from", name="uq_exchange_rate"),
                      CheckConstraint("rate > 0", name="ck_rate_positive"))


GOAL_METRICS = ("roas_min", "cpa_max", "acos_max", "budget_monthly", "roi_min", "cac_max")


class Goal(Base):
    """Meta do workspace, geral (platform nulo) ou por plataforma."""
    __tablename__ = "goals"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str | None] = mapped_column(String(60))
    metric: Mapped[str] = mapped_column(String(20))
    value: Mapped[float] = mapped_column(Float)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    __table_args__ = (CheckConstraint("metric in ('roas_min','cpa_max','acos_max','budget_monthly','roi_min','cac_max')",
                                      name="ck_goal_metric"),
                      CheckConstraint("value > 0 OR metric = 'roi_min'", name="ck_goal_value"))


TENANT_TABLES = ("datasets", "campaigns", "campaign_metrics", "model_results", "chat_sessions", "chat_messages",
                 "custom_platforms", "platform_aliases", "exchange_rates", "goals", "forecast_runs",
                 "alert_rules", "alerts", "alert_runs", "notification_settings")
