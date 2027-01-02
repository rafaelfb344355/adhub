"""Acesso a dados.

Regra de isolamento: toda função que lê ou grava dados de negócio exige
workspace_id explícito, e toda consulta filtra por ele (em cada tabela
envolvida num join, não só na principal). As únicas consultas sem workspace
são as de identidade e associação (usuário por e-mail, workspaces de um
usuário, convites para um e-mail), necessárias para autenticar e autorizar.
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import delete, func, insert, select

from database.connection import get_session
from database.models import (Alert, AlertRule, AlertRun, AuditLog, NotificationSetting, Campaign, CampaignMetric, ChatMessage, ChatSession, CustomPlatform, Dataset,
                             ExchangeRate, ForecastRun, Goal, ModelResult, PlatformAlias, User, Workspace, WorkspaceInvitation,
                             WorkspaceMember)

DIMS = ("platform", "campaign_type", "industry", "country")
METRIC_COLUMNS = ("impressions", "clicks", "ad_spend", "conversions", "revenue")
FINANCE_COLUMNS = ("cogs", "other_costs", "new_customers")   # opcionais (análise financeira)
RECORD_COLUMNS = ("date", *DIMS, "campaign_name", "product", *METRIC_COLUMNS, *FINANCE_COLUMNS)


def _now():
    return datetime.now(timezone.utc)


def _clean(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.date()
    return v


# --------------------------------------------------------------------------- #
# Identidade
# --------------------------------------------------------------------------- #
class UserRepository:
    @staticmethod
    def by_email(email: str) -> User | None:
        return get_session().scalar(select(User).where(User.email == (email or "").strip().lower()))

    @staticmethod
    def by_id(user_id: int) -> User | None:
        return get_session().get(User, user_id)

    @staticmethod
    def create(email: str, name: str, password_hash: str, company: str | None) -> User:
        user = User(email=email.strip().lower(), name=name.strip()[:120], password_hash=password_hash,
                    company=(company or "").strip()[:120] or None)
        get_session().add(user)
        get_session().flush()
        return user

    @staticmethod
    def touch_login(user: User) -> None:
        user.last_login_at = _now()
        get_session().commit()


class AuditRepository:
    @staticmethod
    def log(action: str, workspace_id: int | None = None, user_id: int | None = None, detail: str | None = None,
            ip: str | None = None) -> None:
        s = get_session()
        s.add(AuditLog(action=action, workspace_id=workspace_id, user_id=user_id, detail=(detail or "")[:255] or None, ip=ip))
        s.commit()


# --------------------------------------------------------------------------- #
# Workspaces, membros e convites
# --------------------------------------------------------------------------- #
class WorkspaceRepository:
    @staticmethod
    def create(owner: User, name: str, kind: str, description: str | None = None) -> Workspace:
        s = get_session()
        ws = Workspace(name=name.strip()[:80], kind=kind, owner_id=owner.id, description=(description or "").strip()[:280] or None)
        s.add(ws)
        s.flush()
        s.add(WorkspaceMember(workspace_id=ws.id, user_id=owner.id, role="owner"))
        s.flush()
        return ws

    @staticmethod
    def personal_of(user_id: int) -> Workspace | None:
        return get_session().scalar(select(Workspace).where(Workspace.owner_id == user_id, Workspace.kind == "personal"))

    @staticmethod
    def get(workspace_id: int) -> Workspace | None:
        return get_session().get(Workspace, workspace_id)

    @staticmethod
    def membership(workspace_id: int, user_id: int) -> WorkspaceMember | None:
        return get_session().scalar(select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id))

    @staticmethod
    def for_user(user_id: int) -> list[tuple[Workspace, str]]:
        """Workspaces do usuário com o papel dele: pessoal primeiro, depois por nome."""
        rows = get_session().execute(
            select(Workspace, WorkspaceMember.role).join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(WorkspaceMember.user_id == user_id)).all()
        return sorted(((w, r) for w, r in rows), key=lambda t: (t[0].kind != "personal", t[0].name.lower()))

    @staticmethod
    def members(workspace_id: int) -> list[tuple[WorkspaceMember, User]]:
        rows = get_session().execute(select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id)
                                     .where(WorkspaceMember.workspace_id == workspace_id)).all()
        order = {"owner": 0, "admin": 1, "member": 2}
        return sorted(((m, u) for m, u in rows), key=lambda t: (order[t[0].role], t[1].name.lower()))

    @staticmethod
    def member_count(workspace_id: int) -> int:
        return get_session().scalar(select(func.count()).select_from(WorkspaceMember)
                                    .where(WorkspaceMember.workspace_id == workspace_id)) or 0

    @staticmethod
    def add_member(workspace_id: int, user_id: int, role: str, invited_by: int | None) -> WorkspaceMember:
        m = WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role, invited_by=invited_by)
        get_session().add(m)
        get_session().flush()
        return m

    @staticmethod
    def remove_member(workspace_id: int, user_id: int) -> None:
        s = get_session()
        # Conversas e preferências de e-mail do usuário naquele workspace são pessoais: saem junto.
        # (antes de remover o vínculo: com RLS, sem vínculo as linhas já não seriam visíveis)
        sessions = select(ChatSession.id).where(ChatSession.workspace_id == workspace_id, ChatSession.user_id == user_id)
        s.execute(delete(ChatMessage).where(ChatMessage.workspace_id == workspace_id, ChatMessage.session_id.in_(sessions)))
        s.execute(delete(ChatSession).where(ChatSession.workspace_id == workspace_id, ChatSession.user_id == user_id))
        s.execute(delete(NotificationSetting).where(NotificationSetting.workspace_id == workspace_id,
                                                    NotificationSetting.user_id == user_id))
        s.execute(delete(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id))

    @staticmethod
    def delete(workspace_id: int) -> list[str]:
        """Apaga o workspace e tudo dele. Devolve os caminhos de arquivos para limpar no storage."""
        s = get_session()
        paths = [p for (p,) in s.execute(select(Dataset.storage_path).where(Dataset.workspace_id == workspace_id)) if p]
        for model in (ChatMessage, ChatSession, ModelResult, CampaignMetric, Campaign, Dataset, WorkspaceInvitation,
                      CustomPlatform, PlatformAlias, ExchangeRate, Goal, ForecastRun, Alert, AlertRule, AlertRun,
                      NotificationSetting, WorkspaceMember):
            s.execute(delete(model).where(model.workspace_id == workspace_id))
        s.execute(delete(Workspace).where(Workspace.id == workspace_id))
        return paths


class InvitationRepository:
    @staticmethod
    def create(workspace_id: int, email: str, role: str, invited_by: int) -> WorkspaceInvitation:
        inv = WorkspaceInvitation(workspace_id=workspace_id, email=email.strip().lower(), role=role, invited_by=invited_by)
        get_session().add(inv)
        get_session().flush()
        return inv

    @staticmethod
    def pending(workspace_id: int, email: str) -> WorkspaceInvitation | None:
        return get_session().scalar(select(WorkspaceInvitation).where(
            WorkspaceInvitation.workspace_id == workspace_id, WorkspaceInvitation.email == email.strip().lower(),
            WorkspaceInvitation.status == "pending"))

    @staticmethod
    def for_workspace(workspace_id: int) -> list[WorkspaceInvitation]:
        return list(get_session().scalars(select(WorkspaceInvitation).where(
            WorkspaceInvitation.workspace_id == workspace_id, WorkspaceInvitation.status == "pending")
            .order_by(WorkspaceInvitation.created_at.desc())))

    @staticmethod
    def for_email(email: str) -> list[WorkspaceInvitation]:
        return list(get_session().scalars(select(WorkspaceInvitation).where(
            WorkspaceInvitation.email == email.strip().lower(), WorkspaceInvitation.status == "pending")
            .order_by(WorkspaceInvitation.created_at.desc())))

    @staticmethod
    def get(invitation_id: int) -> WorkspaceInvitation | None:
        return get_session().get(WorkspaceInvitation, invitation_id)


# --------------------------------------------------------------------------- #
# Bases (datasets), campanhas e métricas — sempre por workspace_id
# --------------------------------------------------------------------------- #
class DatasetRepository:
    @staticmethod
    def create(workspace_id: int, **fields) -> Dataset:
        ds = Dataset(workspace_id=workspace_id, **fields)
        get_session().add(ds)
        get_session().flush()
        return ds

    @staticmethod
    def get(workspace_id: int, dataset_id: int) -> Dataset | None:
        return get_session().scalar(select(Dataset).where(Dataset.id == dataset_id, Dataset.workspace_id == workspace_id))

    @staticmethod
    def has_demo(workspace_id: int) -> bool:
        return get_session().scalar(select(Dataset.id).where(Dataset.workspace_id == workspace_id, Dataset.is_demo.is_(True)).limit(1)) is not None

    @staticmethod
    def find_active_by_hash(workspace_id: int, sha256: str) -> Dataset | None:
        return get_session().scalar(select(Dataset).where(
            Dataset.workspace_id == workspace_id, Dataset.file_sha256 == sha256, Dataset.rows_imported > 0))

    @staticmethod
    def list(workspace_id: int, limit: int = 50, offset: int = 0) -> list[Dataset]:
        return list(get_session().scalars(select(Dataset).where(Dataset.workspace_id == workspace_id)
                                          .order_by(Dataset.created_at.desc(), Dataset.id.desc())
                                          .limit(limit).offset(offset)))

    @staticmethod
    def count(workspace_id: int) -> int:
        return get_session().scalar(select(func.count()).select_from(Dataset).where(Dataset.workspace_id == workspace_id)) or 0

    @staticmethod
    def delete(workspace_id: int, dataset_id: int) -> Dataset | None:
        s = get_session()
        ds = DatasetRepository.get(workspace_id, dataset_id)
        if ds is None:
            return None
        s.execute(delete(CampaignMetric).where(CampaignMetric.dataset_id == ds.id, CampaignMetric.workspace_id == workspace_id))
        s.execute(delete(Campaign).where(Campaign.dataset_id == ds.id, Campaign.workspace_id == workspace_id))
        s.delete(ds)
        return ds


class CampaignRepository:
    @staticmethod
    def bulk_insert(workspace_id: int, dataset_id: int, frame: pd.DataFrame, chunk: int = 5000) -> int:
        """Cria uma campanha por combinação (nome + dimensões) e grava as métricas diárias."""
        s = get_session()
        frame = frame.copy()
        for col in ("product", *FINANCE_COLUMNS, "currency"):
            if col not in frame.columns:
                frame[col] = None
        key_cols = list(DIMS) + ["campaign_name", "product"]
        keys = frame[key_cols].astype(object).where(frame[key_cols].notna(), None)
        unique = keys.drop_duplicates()
        objs = {}
        for rec in unique.itertuples(index=False, name=None):
            objs[rec] = Campaign(workspace_id=workspace_id, dataset_id=dataset_id, platform=rec[0], campaign_type=rec[1],
                                 industry=rec[2], country=rec[3], name=rec[4], product=rec[5])
        s.add_all(objs.values())
        s.flush()
        ids = [objs[k].id for k in keys.itertuples(index=False, name=None)]
        value_cols = ("date", *METRIC_COLUMNS, *FINANCE_COLUMNS, "currency")
        rows = [{"workspace_id": workspace_id, "dataset_id": dataset_id, "campaign_id": cid,
                 **{c: _clean(v) for c, v in zip(value_cols, rec)}}
                for cid, rec in zip(ids, frame[list(value_cols)].itertuples(index=False, name=None))]
        for i in range(0, len(rows), chunk):
            s.execute(insert(CampaignMetric), rows[i:i + chunk])
        return len(rows)

    @staticmethod
    def stored_rows(workspace_id: int, platforms: list[str], start, end) -> pd.DataFrame:
        """Linhas já gravadas dessas plataformas no período, com o id de cada uma."""
        cols = [CampaignMetric.id, CampaignMetric.dataset_id, CampaignMetric.date, CampaignMetric.ad_spend,
                func.coalesce(CampaignMetric.currency, Dataset.currency), *(getattr(Campaign, f) for f in DIMS),
                Campaign.name, Campaign.product]
        rows = get_session().execute(
            select(*cols).join(Campaign, Campaign.id == CampaignMetric.campaign_id)
            .join(Dataset, Dataset.id == CampaignMetric.dataset_id)
            .where(CampaignMetric.workspace_id == workspace_id, Campaign.platform.in_(platforms),
                   CampaignMetric.date >= start, CampaignMetric.date <= end)).all()
        return pd.DataFrame(rows, columns=["id", "dataset_id", "date", "ad_spend", "currency", *DIMS,
                                           "campaign_name", "product"])

    @staticmethod
    def delete_rows(workspace_id: int, ids: list[int], chunk: int = 500) -> None:
        s = get_session()
        for i in range(0, len(ids), chunk):
            s.execute(delete(CampaignMetric).where(CampaignMetric.workspace_id == workspace_id,
                                                   CampaignMetric.id.in_(ids[i:i + chunk])))
        used = select(CampaignMetric.campaign_id).where(CampaignMetric.workspace_id == workspace_id)
        s.execute(delete(Campaign).where(Campaign.workspace_id == workspace_id, Campaign.id.not_in(used)))

    @staticmethod
    def dataset_extent(workspace_id: int, dataset_id: int) -> tuple:
        """(linhas, primeira data, última data) que a base ainda tem."""
        return get_session().execute(
            select(func.count(), func.min(CampaignMetric.date), func.max(CampaignMetric.date))
            .where(CampaignMetric.workspace_id == workspace_id, CampaignMetric.dataset_id == dataset_id)).one()

    @staticmethod
    def _filtered(stmt, workspace_id: int, spec):
        stmt = stmt.where(CampaignMetric.workspace_id == workspace_id, Campaign.workspace_id == workspace_id,
                          Dataset.workspace_id == workspace_id)
        if spec is None:
            return stmt
        if spec.start:
            stmt = stmt.where(CampaignMetric.date >= spec.start)
        if spec.end:
            stmt = stmt.where(CampaignMetric.date <= spec.end)
        for f in DIMS:
            values = getattr(spec, f)
            if values:
                stmt = stmt.where(getattr(Campaign, f).in_(values))   # parâmetros vinculados
        return stmt

    @staticmethod
    def load_frame(workspace_id: int, spec=None) -> pd.DataFrame:
        cols = [CampaignMetric.date, Campaign.platform, Campaign.campaign_type, Campaign.industry, Campaign.country,
                Campaign.name, Campaign.product, *(getattr(CampaignMetric, c) for c in (*METRIC_COLUMNS, *FINANCE_COLUMNS)),
                func.coalesce(CampaignMetric.currency, Dataset.currency), Dataset.currency_assumed, Dataset.is_demo]
        stmt = (select(*cols).join(Campaign, Campaign.id == CampaignMetric.campaign_id)
                .join(Dataset, Dataset.id == CampaignMetric.dataset_id))
        rows = get_session().execute(CampaignRepository._filtered(stmt, workspace_id, spec)).all()
        df = pd.DataFrame(rows, columns=[*RECORD_COLUMNS, "currency", "currency_assumed", "is_demo"])
        if not df.empty:
            df["date"] = pd.to_datetime(df["date"])
            for c in (*METRIC_COLUMNS, *FINANCE_COLUMNS):
                df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
        return df

    @staticmethod
    def filter_options(workspace_id: int) -> dict:
        s = get_session()
        out = {}
        for f in DIMS:
            col = getattr(Campaign, f)
            out[f] = [v for (v,) in s.execute(select(col).where(Campaign.workspace_id == workspace_id).distinct().order_by(col))]
        lo, hi = s.execute(select(func.min(CampaignMetric.date), func.max(CampaignMetric.date))
                           .where(CampaignMetric.workspace_id == workspace_id)).one()
        out["min_date"] = lo.isoformat() if lo else None
        out["max_date"] = hi.isoformat() if hi else None
        return out

    @staticmethod
    def count(workspace_id: int) -> int:
        return get_session().scalar(select(func.count()).select_from(CampaignMetric)
                                    .where(CampaignMetric.workspace_id == workspace_id)) or 0


# --------------------------------------------------------------------------- #
# Resultados de modelos
# --------------------------------------------------------------------------- #
class ModelResultRepository:
    @staticmethod
    def fingerprint(workspace_id: int) -> str:
        # O SQLite reaproveita o id de uma base apagada: sem a data de criação, reimportar a planilha corrigida com o
        # mesmo número de linhas devolveria os resultados antigos.
        rows = get_session().execute(select(Dataset.id, Dataset.rows_imported, Dataset.created_at)
                                     .where(Dataset.workspace_id == workspace_id).order_by(Dataset.id)).all()
        from services.currency import rates_signature   # cotação/moeda mudam o resultado dos modelos
        return hashlib.sha256(f"{workspace_id}:{rows!r}:{rates_signature(workspace_id)}".encode()).hexdigest()

    @staticmethod
    def get(workspace_id: int, model_type: str, params_hash: str, fp: str) -> ModelResult | None:
        return get_session().scalar(select(ModelResult).where(
            ModelResult.workspace_id == workspace_id, ModelResult.model_type == model_type,
            ModelResult.params_hash == params_hash, ModelResult.data_fingerprint == fp))

    @staticmethod
    def save(workspace_id: int, model_type: str, params_hash: str, fp: str, payload: dict, duration_ms: int):
        s = get_session()
        s.execute(delete(ModelResult).where(ModelResult.workspace_id == workspace_id, ModelResult.model_type == model_type,
                                            ModelResult.data_fingerprint != fp))
        s.add(ModelResult(workspace_id=workspace_id, model_type=model_type, params_hash=params_hash,
                          data_fingerprint=fp, payload_json=payload, duration_ms=duration_ms))
        s.commit()


# --------------------------------------------------------------------------- #
# Conversas com o agente (por workspace E usuário)
# --------------------------------------------------------------------------- #
class ChatRepository:
    @staticmethod
    def create_session(workspace_id: int, user_id: int, title: str) -> ChatSession:
        s = ChatSession(workspace_id=workspace_id, user_id=user_id, title=title[:120])
        get_session().add(s)
        get_session().flush()
        return s

    @staticmethod
    def get_session(workspace_id: int, user_id: int, session_id: int) -> ChatSession | None:
        return get_session().scalar(select(ChatSession).where(
            ChatSession.id == session_id, ChatSession.workspace_id == workspace_id, ChatSession.user_id == user_id))

    @staticmethod
    def list_sessions(workspace_id: int, user_id: int, limit: int = 30, offset: int = 0) -> list[ChatSession]:
        return list(get_session().scalars(select(ChatSession).where(
            ChatSession.workspace_id == workspace_id, ChatSession.user_id == user_id)
            .order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()).limit(limit).offset(offset)))

    @staticmethod
    def count_sessions(workspace_id: int, user_id: int) -> int:
        return get_session().scalar(select(func.count()).select_from(ChatSession).where(
            ChatSession.workspace_id == workspace_id, ChatSession.user_id == user_id)) or 0

    @staticmethod
    def add_message(session: ChatSession, role: str, content: str, **fields) -> ChatMessage:
        m = ChatMessage(session_id=session.id, workspace_id=session.workspace_id, role=role, content=content, **fields)
        get_session().add(m)
        session.updated_at = _now()
        return m

    @staticmethod
    def delete_session(workspace_id: int, user_id: int, session_id: int) -> bool:
        s = ChatRepository.get_session(workspace_id, user_id, session_id)
        if s is None:
            return False
        get_session().execute(delete(ChatMessage).where(ChatMessage.session_id == s.id, ChatMessage.workspace_id == workspace_id))
        get_session().delete(s)
        get_session().commit()
        return True


class PlatformRepository:
    """Plataformas e apelidos próprios do workspace."""

    @staticmethod
    def custom(workspace_id: int) -> list[CustomPlatform]:
        return list(get_session().scalars(select(CustomPlatform).where(CustomPlatform.workspace_id == workspace_id)
                                          .order_by(CustomPlatform.name)))

    @staticmethod
    def aliases(workspace_id: int) -> list[PlatformAlias]:
        return list(get_session().scalars(select(PlatformAlias).where(PlatformAlias.workspace_id == workspace_id)
                                          .order_by(PlatformAlias.platform, PlatformAlias.alias)))

    @staticmethod
    def add_custom(workspace_id: int, name: str, category: str, user_id: int | None) -> CustomPlatform:
        cp = CustomPlatform(workspace_id=workspace_id, name=name, category=category, created_by=user_id)
        get_session().add(cp)
        get_session().flush()
        return cp

    @staticmethod
    def add_alias(workspace_id: int, alias: str, platform: str, user_id: int | None) -> PlatformAlias:
        s = get_session()
        existing = s.scalar(select(PlatformAlias).where(PlatformAlias.workspace_id == workspace_id, PlatformAlias.alias == alias))
        if existing:
            existing.platform = platform
            return existing
        pa = PlatformAlias(workspace_id=workspace_id, alias=alias, platform=platform, created_by=user_id)
        s.add(pa)
        s.flush()
        return pa

    @staticmethod
    def delete_alias(workspace_id: int, alias_id: int) -> bool:
        r = get_session().execute(delete(PlatformAlias).where(PlatformAlias.workspace_id == workspace_id,
                                                              PlatformAlias.id == alias_id))
        return r.rowcount > 0

    @staticmethod
    def delete_custom(workspace_id: int, platform_id: int) -> CustomPlatform | None:
        s = get_session()
        cp = s.scalar(select(CustomPlatform).where(CustomPlatform.workspace_id == workspace_id, CustomPlatform.id == platform_id))
        if cp is None:
            return None
        s.execute(delete(PlatformAlias).where(PlatformAlias.workspace_id == workspace_id, PlatformAlias.platform == cp.name))
        s.delete(cp)
        return cp


class RateRepository:
    @staticmethod
    def list(workspace_id: int) -> list[ExchangeRate]:
        return list(get_session().scalars(select(ExchangeRate).where(ExchangeRate.workspace_id == workspace_id)
                                          .order_by(ExchangeRate.currency, ExchangeRate.valid_from)))

    @staticmethod
    def upsert(workspace_id: int, currency: str, rate: float, valid_from, note: str | None, user_id: int | None) -> ExchangeRate:
        s = get_session()
        r = s.scalar(select(ExchangeRate).where(ExchangeRate.workspace_id == workspace_id, ExchangeRate.currency == currency,
                                                ExchangeRate.valid_from == valid_from))
        if r is None:
            r = ExchangeRate(workspace_id=workspace_id, currency=currency, valid_from=valid_from, created_by=user_id)
            s.add(r)
        r.rate, r.note = rate, note
        s.flush()
        return r

    @staticmethod
    def delete(workspace_id: int, rate_id: int) -> bool:
        r = get_session().execute(delete(ExchangeRate).where(ExchangeRate.workspace_id == workspace_id,
                                                             ExchangeRate.id == rate_id))
        return r.rowcount > 0

    @staticmethod
    def delete_all(workspace_id: int) -> None:
        get_session().execute(delete(ExchangeRate).where(ExchangeRate.workspace_id == workspace_id))


class GoalRepository:
    @staticmethod
    def list(workspace_id: int) -> list[Goal]:
        return list(get_session().scalars(select(Goal).where(Goal.workspace_id == workspace_id)
                                          .order_by(Goal.platform.is_not(None), Goal.platform, Goal.metric)))

    @staticmethod
    def upsert(workspace_id: int, platform: str | None, metric: str, value: float, user_id: int | None) -> Goal:
        s = get_session()
        cond = Goal.platform.is_(None) if platform is None else Goal.platform == platform
        g = s.scalar(select(Goal).where(Goal.workspace_id == workspace_id, cond, Goal.metric == metric))
        if g is None:
            g = Goal(workspace_id=workspace_id, platform=platform, metric=metric, created_by=user_id)
            s.add(g)
        g.value = value
        s.flush()
        return g

    @staticmethod
    def delete(workspace_id: int, goal_id: int) -> bool:
        r = get_session().execute(delete(Goal).where(Goal.workspace_id == workspace_id, Goal.id == goal_id))
        return r.rowcount > 0


class ForecastRunRepository:
    @staticmethod
    def record(workspace_id: int, horizon: int, result: dict, filters: dict) -> None:
        s = get_session()
        for target, v in (result.get("targets") or {}).items():
            if v.get("status") != "ok":
                continue
            chosen = v["validation"]["models"][v["model"]]
            base = v["validation"]["models"].get("seasonal_naive", {})
            s.add(ForecastRun(workspace_id=workspace_id, target=target, horizon=horizon, model=v["model"],
                              mae=chosen.get("mae"), rmse=chosen.get("rmse"), mape=chosen.get("mape"),
                              total_error_pct=chosen.get("total_error_pct"), baseline_mae=base.get("mae"),
                              folds=v["validation"]["folds"], history_days=result.get("history_days", 0),
                              filters_json=filters))

    @staticmethod
    def list(workspace_id: int, limit: int, offset: int) -> list[ForecastRun]:
        return list(get_session().scalars(select(ForecastRun).where(ForecastRun.workspace_id == workspace_id)
                                          .order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())
                                          .limit(limit).offset(offset)))

    @staticmethod
    def count(workspace_id: int) -> int:
        return get_session().scalar(select(func.count()).select_from(ForecastRun)
                                    .where(ForecastRun.workspace_id == workspace_id)) or 0
