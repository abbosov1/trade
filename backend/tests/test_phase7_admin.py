import pytest
from httpx import AsyncClient
from backend.app.models.user import User


@pytest.mark.asyncio
async def test_admin_rbac_protection(client: AsyncClient, trader_auth_headers: dict, admin_auth_headers: dict):
    """Verify administrative endpoints reject unauthenticated and non-admin users, allowing admins."""
    # 1. Unauthenticated request rejected (401)
    res_unauth = await client.get("/api/v1/admin/system-health")
    assert res_unauth.status_code == 401

    # 2. Trader user rejected (403 Forbidden)
    res_trader = await client.get("/api/v1/admin/system-health", headers=trader_auth_headers)
    assert res_trader.status_code == 403
    assert "Operation not permitted" in res_trader.json()["detail"]

    # 3. Admin user authorized (200 OK)
    res_admin = await client.get("/api/v1/admin/system-health", headers=admin_auth_headers)
    assert res_admin.status_code == 200
    data = res_admin.json()
    assert "database" in data
    assert "risk_engine" in data
    assert "broadcaster" in data


@pytest.mark.asyncio
async def test_admin_killswitch_activation_and_audit(client: AsyncClient, admin_auth_headers: dict, trader_auth_headers: dict):
    """Verify admin emergency kill switch halts execution with reason and writes immutable audit log."""
    # 1. Non-admin cannot toggle killswitch
    res_fail = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "HALT", "reason": "Unauthorized attempt"},
        headers=trader_auth_headers,
    )
    assert res_fail.status_code == 403

    # 2. Rejection on missing or too-short reason
    res_short = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "HALT", "reason": "bad"},
        headers=admin_auth_headers,
    )
    assert res_short.status_code == 422

    # 3. Admin successfully activates emergency HALT
    res_halt = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "HALT", "reason": "Elevated market volatility before major unscheduled geopolitical event."},
        headers=admin_auth_headers,
    )
    assert res_halt.status_code == 200
    halt_data = res_halt.json()
    assert halt_data["global_kill_switch_active"] is True
    assert halt_data["platform_halted"] is True
    assert halt_data["action"] == "HALTED_ALL_EXECUTION"

    # 4. Audit log is created
    res_audit = await client.get("/api/v1/admin/audit-logs", headers=admin_auth_headers)
    assert res_audit.status_code == 200
    audit_logs = res_audit.json()
    assert len(audit_logs) >= 1
    assert audit_logs[0]["action"] == "KILLSWITCH_HALT"
    assert "geopolitical event" in audit_logs[0]["reason"]

    # 5. Clear administrative halt (initiates probationary recovery)
    res_clear = await client.post(
        "/api/v1/admin/killswitch",
        json={"action": "CLEAR", "reason": "Geopolitical situation normalized; initiating probationary risk recovery."},
        headers=admin_auth_headers,
    )
    assert res_clear.status_code == 200
    clear_data = res_clear.json()
    assert clear_data["global_kill_switch_active"] is False
    assert clear_data["action"] == "INITIATED_PROBATIONARY_RECOVERY"


@pytest.mark.asyncio
async def test_risk_policy_configuration_management(client: AsyncClient, admin_auth_headers: dict, trader_auth_headers: dict):
    """Verify bounded, versioned modification of strictly allowlisted risk policy parameters."""
    # 1. Non-admin forbidden
    res_get_trader = await client.get("/api/v1/admin/risk-policy", headers=trader_auth_headers)
    assert res_get_trader.status_code == 403

    # 2. Get current policy configuration
    res_get = await client.get("/api/v1/admin/risk-policy", headers=admin_auth_headers)
    assert res_get.status_code == 200
    pol_data = res_get.json()
    assert "parameters" in pol_data
    assert "configuration_fingerprint" in pol_data
    assert len(pol_data["configuration_fingerprint"]) == 16

    # 3. Reject out-of-bounds parameter (e.g. risk fraction 15%, max is 3%)
    res_oob = await client.post(
        "/api/v1/admin/risk-policy",
        json={"max_per_trade_risk_fraction": 0.15, "reason": "Overly aggressive risk"},
        headers=admin_auth_headers,
    )
    assert res_oob.status_code == 422

    # 4. Valid bounded update
    res_update = await client.post(
        "/api/v1/admin/risk-policy",
        json={
            "max_per_trade_risk_fraction": 0.015,
            "max_portfolio_heat_fraction": 0.05,
            "reason": "Calibrated expansion of heat budget following quarterly risk committee review.",
        },
        headers=admin_auth_headers,
    )
    assert res_update.status_code == 200
    updated = res_update.json()
    assert updated["parameters"]["max_per_trade_risk_fraction"] == 0.015
    assert updated["parameters"]["max_portfolio_heat_fraction"] == 0.05
    assert len(updated["configuration_fingerprint"]) == 16


@pytest.mark.asyncio
async def test_admin_models_registry_listing(client: AsyncClient, admin_auth_headers: dict):
    """Verify admin can inspect registered model versions and validation metrics."""
    res = await client.get("/api/v1/admin/models", headers=admin_auth_headers)
    assert res.status_code == 200
    assert isinstance(res.json(), list)
