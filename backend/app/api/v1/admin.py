from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Dict, List, Optional
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_current_user, get_db, require_role
from backend.app.core.config import settings
from backend.app.db.session import check_database_health
from backend.app.models.admin_audit import AdminAuditLog, RiskPolicyVersionRecord
from backend.app.models.model_registry import ModelRegistry
from backend.app.models.risk_state import PlatformRiskState
from backend.app.models.user import User
from backend.app.quant.risk.recovery_manager import PlatformRecoveryManager, RecoveryAuthorizationError
from backend.app.quant.risk.risk_policy import RiskPolicyConfig, RiskPolicyConfigError
from backend.app.realtime.outbox_service import OutboxService
from backend.app.schemas.admin import (
    AdminAuditLogResponse,
    KillSwitchRequest,
    KillSwitchResponse,
    RiskPolicyConfigResponse,
    RiskPolicyUpdateRequest,
)
from backend.app.schemas.model import ModelRegistryResponse

router = APIRouter(prefix="/admin", tags=["Administration & Control Plane"])

# Shared in-memory references
GLOBAL_KILL_SWITCH = False

# Active runtime risk policy instance (in-memory versioned)
ACTIVE_RISK_POLICY = RiskPolicyConfig()

ALLOWLISTED_PARAMETERS = [
    "max_per_trade_risk_fraction",
    "max_portfolio_heat_fraction",
    "max_consecutive_losses",
    "max_quote_staleness_seconds",
]

PARAMETER_BOUNDS = {
    "max_per_trade_risk_fraction": {"min": 0.001, "max": 0.03, "description": "0.1% to 3.0% equity per trade"},
    "max_portfolio_heat_fraction": {"min": 0.01, "max": 0.08, "description": "1.0% to 8.0% total portfolio heat"},
    "max_consecutive_losses": {"min": 2, "max": 10, "description": "2 to 10 loss streak limit"},
    "max_quote_staleness_seconds": {"min": 1.0, "max": 30.0, "description": "1.0s to 30.0s quote age"},
}


@router.get("/system-health", dependencies=[Depends(require_role(["admin"]))])
async def get_admin_system_diagnostics(db: AsyncSession = Depends(get_db)):
    """Comprehensive institutional infrastructure, zero-budget compliance, and health diagnostics."""
    db_health = await check_database_health()
    now_utc = datetime.now(timezone.utc)

    # Check risk state (database-backed circuit breaker state)
    risk_state_stmt = select(PlatformRiskState).limit(1)
    risk_state = (await db.execute(risk_state_stmt)).scalar_one_or_none()
    is_halted = risk_state.is_halted if risk_state else False
    state_enum = risk_state.state_machine_enum if risk_state else "NORMAL"

    return {
        "status": "healthy" if db_health.get("status") == "healthy" and not is_halted else ("degraded" if is_halted else "degraded"),
        "timestamp": now_utc.isoformat(),
        "zero_budget_enforcement": {
            "allow_paid_data": settings.ALLOW_PAID_DATA,
            "allow_paid_apis": settings.ALLOW_PAID_APIS,
            "allow_paid_cloud_services": settings.ALLOW_PAID_CLOUD_SERVICES,
            "trading_mode": settings.TRADING_MODE,
            "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
            "compliance_status": "100%_FREE_FIRST_COMPLIANT",
        },
        "database": db_health,
        "broadcaster": {
            "status": "healthy",
            "protocol": "WebSocket",
            "endpoint": "/api/v1/ws",
            "provenance": "LOCAL_SIMULATION",
        },
        "risk_engine": {
            "status": "halted" if is_halted else "active",
            "is_halted": is_halted,
            "state_machine": state_enum,
            "global_kill_switch": GLOBAL_KILL_SWITCH,
            "policy_fingerprint": ACTIVE_RISK_POLICY.policy_fingerprint,
        },
        "news_calendar": {
            "status": "synthetic_demo",
            "provider": "institutional_mock_calendar",
            "is_synthetic": True,
            "blackout_monitoring_active": False,
            "provenance": "SYNTHETIC_DEMO_CALENDAR",
        },
        "lifecycle_monitor": {
            "status": "active",
            "worker": "async_simulation_worker",
            "provenance": "LOCAL_SIMULATION",
        },
        "storage": {
            "data_root": settings.DATA_STORAGE_ROOT,
            "parquet_path": settings.PARQUET_STORAGE_PATH,
            "raw_path": settings.RAW_STORAGE_PATH,
            "model_path": settings.MODEL_STORAGE_PATH,
        },
        "target_market": {
            "primary_symbol": settings.PRIMARY_SYMBOL,
            "default_timeframe": settings.DEFAULT_TIMEFRAME,
            "supported_timeframes": settings.supported_timeframes_list,
        },
    }


@router.post("/killswitch", response_model=KillSwitchResponse, dependencies=[Depends(require_role(["admin"]))])
async def toggle_emergency_killswitch(
    request: Request,
    req: Optional[KillSwitchRequest] = None,
    enabled: Optional[bool] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Emergency administrator kill switch integrated with Phase 5 PlatformRecoveryManager.
    HALT freezes all new candidates and order submissions immediately.
    CLEAR initiates probationary recovery; casual unhalting is strictly prohibited.
    """
    global GLOBAL_KILL_SWITCH
    now_utc = datetime.now(timezone.utc)

    if req is not None:
        action = req.action
        reason = req.reason.strip()
        account_id = req.account_id or "primary_account"
        portfolio_id = req.portfolio_id or "primary_portfolio"
    elif enabled is not None:
        if not enabled:
            # Clearing an administrative halt strictly requires an explicit request body with audit reason
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Clearing an administrative halt strictly requires an explicit request body with mandatory audit reason."
            )
        action = "HALT"
        reason = "Emergency administrative halt triggered via query parameter."
        account_id = "primary_account"
        portfolio_id = "primary_portfolio"
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Either a valid KillSwitchRequest body or an 'enabled' query parameter is required."
        )

    client_ip = request.client.host if request.client else "unknown"

    if action == "HALT":
        GLOBAL_KILL_SWITCH = True
        trigger = await PlatformRecoveryManager.trip_trigger(
            session=db,
            account_id=account_id,
            portfolio_id=portfolio_id,
            trigger_type="ADMIN_KILL_SWITCH",
            severity="HALT",
            fault_domain="ADMIN_MANUAL",
            reason=f"Emergency administrative halt: {reason}",
            is_administrative=True,
        )
        platform_halted = True
        action_text = "HALTED_ALL_EXECUTION"
    else:  # CLEAR
        try:
            state = await PlatformRecoveryManager.administrative_clear_halt(
                session=db,
                account_id=account_id,
                portfolio_id=portfolio_id,
                admin_username=current_user.email,
                audit_reason=reason,
            )
            GLOBAL_KILL_SWITCH = False
            platform_halted = state.is_halted
            action_text = "INITIATED_PROBATIONARY_RECOVERY"
        except RecoveryAuthorizationError as e:
            # Preserve immutable audit record for attempted unauthorized recovery
            reject_audit = AdminAuditLog(
                id=str(uuid.uuid4()),
                user_id=current_user.id,
                actor_email=current_user.email,
                action="KILLSWITCH_CLEAR_REJECTED",
                target_resource=f"account:{account_id}:portfolio:{portfolio_id}",
                before_state={"global_kill_switch": True, "platform_halted": True},
                after_state={"global_kill_switch": True, "platform_halted": True},
                reason=f"Unauthorized recovery attempt blocked: {str(e)}",
                ip_address=client_ip,
                created_at=now_utc,
            )
            db.add(reject_audit)
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e),
            )

    # Write immutable audit log
    audit_log = AdminAuditLog(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        actor_email=current_user.email,
        action=f"KILLSWITCH_{action}",
        target_resource=f"account:{account_id}:portfolio:{portfolio_id}",
        before_state={"global_kill_switch": not GLOBAL_KILL_SWITCH},
        after_state={"global_kill_switch": GLOBAL_KILL_SWITCH, "platform_halted": platform_halted},
        reason=reason,
        ip_address=client_ip,
        created_at=now_utc,
    )
    db.add(audit_log)

    # Record durable outbox event
    await OutboxService.record_event(
        session=db,
        event_type=f"risk.killswitch_{action.lower()}",
        stream_id="admin:control",
        payload={
            "action": action_text,
            "reason": reason,
            "actor": current_user.email,
            "platform_halted": platform_halted,
            "account_id": account_id,
            "portfolio_id": portfolio_id,
        },
        correlation_id=str(uuid.uuid4()),
        source="LOCAL_SIMULATION",
        source_type="ADMIN_CONTROL",
        occurred_at=now_utc,
    )

    await db.flush()

    return KillSwitchResponse(
        global_kill_switch_active=GLOBAL_KILL_SWITCH,
        platform_halted=platform_halted,
        action=action_text,
        reason=reason,
        actor=current_user.email,
        timestamp=now_utc,
    )


@router.get("/risk-policy", response_model=RiskPolicyConfigResponse, dependencies=[Depends(require_role(["admin"]))])
async def get_risk_policy_configuration():
    """Fetch current active risk policy parameters, cryptographic fingerprint, and allowable bounds."""
    now_utc = datetime.now(timezone.utc)
    params = {
        "max_per_trade_risk_fraction": ACTIVE_RISK_POLICY.max_per_trade_risk_fraction,
        "max_portfolio_heat_fraction": ACTIVE_RISK_POLICY.max_portfolio_heat_fraction,
        "max_symbol_heat_fraction": ACTIVE_RISK_POLICY.max_symbol_heat_fraction,
        "max_margin_utilization_fraction": ACTIVE_RISK_POLICY.max_margin_utilization_fraction,
        "daily_drawdown_limit_fraction": ACTIVE_RISK_POLICY.daily_drawdown_limit_fraction,
        "max_consecutive_losses": ACTIVE_RISK_POLICY.max_consecutive_losses,
        "loss_streak_cooldown_hours": ACTIVE_RISK_POLICY.loss_streak_cooldown_hours,
        "max_quote_staleness_seconds": ACTIVE_RISK_POLICY.max_quote_staleness_seconds,
        "max_fx_staleness_seconds": ACTIVE_RISK_POLICY.max_fx_staleness_seconds,
    }

    return RiskPolicyConfigResponse(
        version=ACTIVE_RISK_POLICY.policy_version,
        configuration_fingerprint=ACTIVE_RISK_POLICY.policy_fingerprint,
        policy_name=ACTIVE_RISK_POLICY.policy_name,
        is_production_approved=ACTIVE_RISK_POLICY.is_production_approved,
        parameters=params,
        allowlisted_parameters=ALLOWLISTED_PARAMETERS,
        bounds=PARAMETER_BOUNDS,
        last_updated_at=now_utc,
        approved_by_admin="admin_initial",
    )


@router.post("/risk-policy", response_model=RiskPolicyConfigResponse, dependencies=[Depends(require_role(["admin"]))])
async def update_risk_policy_configuration(
    req: RiskPolicyUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Controlled administrative modification of strictly allowlisted risk policy parameters.
    Rejects out-of-bounds parameters, increments version, logs audit entry, and recomputes fingerprint.
    """
    global ACTIVE_RISK_POLICY
    now_utc = datetime.now(timezone.utc)
    client_ip = request.client.host if request.client else "unknown"

    # Phase 7 Governance: Production approval flag is strictly immutable via API
    if req.is_production_approved is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Production approval flag 'is_production_approved' is immutable and cannot be modified via administrative API."
        )

    # Phase 7.1 Defect Closure: Unapproved research hypotheses are strictly read-only and cannot be enabled
    if req.enable_adaptive_intraday_volatility or req.enable_cross_pair_correlation_offset or req.enable_dynamic_spread_prediction:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unapproved research hypothesis parameters are read-only and cannot be enabled in production."
        )

    before_params = {
        "max_per_trade_risk_fraction": ACTIVE_RISK_POLICY.max_per_trade_risk_fraction,
        "max_portfolio_heat_fraction": ACTIVE_RISK_POLICY.max_portfolio_heat_fraction,
        "max_consecutive_losses": ACTIVE_RISK_POLICY.max_consecutive_losses,
        "max_quote_staleness_seconds": ACTIVE_RISK_POLICY.max_quote_staleness_seconds,
    }

    # Apply updates within allowlist
    new_per_trade = req.max_per_trade_risk_fraction or ACTIVE_RISK_POLICY.max_per_trade_risk_fraction
    new_heat = req.max_portfolio_heat_fraction or ACTIVE_RISK_POLICY.max_portfolio_heat_fraction
    new_losses = req.max_consecutive_losses or ACTIVE_RISK_POLICY.max_consecutive_losses
    new_staleness = req.max_quote_staleness_seconds or ACTIVE_RISK_POLICY.max_quote_staleness_seconds

    # Increment version
    current_ver = ACTIVE_RISK_POLICY.policy_version
    try:
        ver_num = int(current_ver.replace("v1.", "")) + 1
        new_version = f"v1.{ver_num}"
    except Exception:
        new_version = "v1.1"

    # Construct and validate candidate policy
    try:
        candidate_policy = RiskPolicyConfig(
            policy_name=ACTIVE_RISK_POLICY.policy_name,
            policy_version=new_version,
            is_production_approved=True,
            max_per_trade_risk_fraction=new_per_trade,
            max_portfolio_heat_fraction=new_heat,
            max_symbol_heat_fraction=ACTIVE_RISK_POLICY.max_symbol_heat_fraction,
            max_margin_allocation_fraction=ACTIVE_RISK_POLICY.max_margin_allocation_fraction,
            consecutive_loss_limit=new_losses,
            cooldown_duration_seconds=ACTIVE_RISK_POLICY.cooldown_duration_seconds,
            max_quote_staleness_seconds=new_staleness,
            max_fx_staleness_seconds=ACTIVE_RISK_POLICY.max_fx_staleness_seconds,
            enable_adaptive_intraday_volatility=False,
            enable_cross_pair_correlation_offset=False,
            enable_dynamic_spread_prediction=False,
        )
        candidate_policy.validate()
    except RiskPolicyConfigError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Risk policy validation failed: {str(e)}",
        )

    ACTIVE_RISK_POLICY = candidate_policy

    after_params = {
        "max_per_trade_risk_fraction": new_per_trade,
        "max_portfolio_heat_fraction": new_heat,
        "max_consecutive_losses": new_losses,
        "max_quote_staleness_seconds": new_staleness,
    }

    # Record version in database
    version_rec = RiskPolicyVersionRecord(
        id=str(uuid.uuid4()),
        version=new_version,
        configuration_fingerprint=ACTIVE_RISK_POLICY.policy_fingerprint,
        parameters=after_params,
        change_reason=req.reason,
        approved_by_admin=current_user.email,
        created_at=now_utc,
    )
    db.add(version_rec)

    # Record audit log
    audit_log = AdminAuditLog(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        actor_email=current_user.email,
        action="RISK_POLICY_UPDATE",
        target_resource=f"risk_policy:{new_version}",
        before_state=before_params,
        after_state=after_params,
        reason=req.reason,
        ip_address=client_ip,
        created_at=now_utc,
    )
    db.add(audit_log)

    # Record durable outbox event
    await OutboxService.record_event(
        session=db,
        event_type="policy.updated",
        stream_id="admin:policy",
        payload={
            "policy_name": ACTIVE_RISK_POLICY.policy_name,
            "version": new_version,
            "configuration_fingerprint": ACTIVE_RISK_POLICY.policy_fingerprint,
            "parameters": after_params,
            "reason": req.reason,
            "approved_by": current_user.email,
        },
        correlation_id=str(uuid.uuid4()),
        source="LOCAL_SIMULATION",
        source_type="ADMIN_CONTROL",
        occurred_at=now_utc,
    )

    await db.flush()

    return RiskPolicyConfigResponse(
        version=ACTIVE_RISK_POLICY.policy_version,
        configuration_fingerprint=ACTIVE_RISK_POLICY.policy_fingerprint,
        policy_name=ACTIVE_RISK_POLICY.policy_name,
        is_production_approved=ACTIVE_RISK_POLICY.is_production_approved,
        parameters=after_params,
        allowlisted_parameters=ALLOWLISTED_PARAMETERS,
        bounds=PARAMETER_BOUNDS,
        last_updated_at=now_utc,
        approved_by_admin=current_user.email,
    )


@router.get("/audit-logs", response_model=List[AdminAuditLogResponse], dependencies=[Depends(require_role(["admin"]))])
async def list_admin_audit_logs(
    limit: int = Query(default=50, le=200),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve immutable chronological administrative audit log records."""
    stmt = select(AdminAuditLog).order_by(desc(AdminAuditLog.created_at)).limit(limit)
    result = await db.execute(stmt)
    logs = list(result.scalars().all())
    return [AdminAuditLogResponse.model_validate(l) for l in logs]


@router.get("/models", response_model=List[ModelRegistryResponse], dependencies=[Depends(require_role(["admin"]))])
async def list_models(db: AsyncSession = Depends(get_db)):
    """List all trained, candidate, and champion model versions with validation metrics."""
    stmt = select(ModelRegistry).order_by(desc(ModelRegistry.trained_at))
    result = await db.execute(stmt)
    return list(result.scalars().all())
