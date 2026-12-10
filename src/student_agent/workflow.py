"""L3A multi-agent workflow: coordinator + order/payment/shipment/refund/policy agents + verifier.

Rule-based only (no LLM). All facts come from MCP evidence through ``gateway``; the customer
message is a claim, never a fact. Money is handled in integer cents to avoid float drift.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway, ToolOutcome
from .trace import TraceWriter

LATE_WORDS = re.compile(r"late|after the promised|never received|did not arrive|didn't arrive", re.I)


def cents(value: Any) -> int:
    return round(float(value or 0) * 100)


def brl(c: int) -> float:
    return round(c / 100, 2)


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("T", " ").replace("Z", "")) if value else None


def _day(value: str | None) -> str | None:
    return value[:10] if value else None


@dataclass
class Ctx:
    """Per-case state shared by the agents. ``refs`` maps tool name -> evidence_ref received."""

    case: dict[str, Any]
    gateway: ResilientGateway
    trace: TraceWriter
    cid: str = ""
    order_id: str | None = None
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    all_refs: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.cid = self.case["case_id"]
        ids = self.case.get("referenced_order_ids") or []
        self.order_id = ids[0] if ids else None

    # -- trace helpers -------------------------------------------------------------------
    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.cid, event_type="task_assigned", actor="coordinator",
                        target=agent, decision_code=code)

    def consumed(self, agent: str, tool: str, ev: dict[str, Any]) -> None:
        self.trace.emit(case_id=self.cid, event_type="tool_result_consumed", actor=agent,
                        tool_name=tool, evidence_refs=[ev["evidence_ref"]])

    def handoff(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.cid, event_type="handoff", actor=agent,
                        target="coordinator", decision_code=code)

    # -- tool access ---------------------------------------------------------------------
    async def fetch(self, agent: str, tool: str, **args: str) -> dict[str, Any] | None:
        """Call a tool through the resilient gateway; ``None`` (and ``missing``) if unreachable."""
        key = tool + ":" + ",".join(f"{k}={v}" for k, v in sorted(args.items()))
        if key in self.evidence:
            return self.evidence[key]
        outcome: ToolOutcome = await self.gateway.try_call(tool, case_id=self.cid, **args)
        if not outcome.ok or outcome.evidence is None:
            self.missing.append(tool)
            return None
        ev = outcome.evidence
        self.evidence[key] = ev
        self.all_refs.add(ev["evidence_ref"])
        self.consumed(agent, tool, ev)
        return ev


# ---------------------------------------------------------------------------------------
# Output builder
# ---------------------------------------------------------------------------------------
def build_output(
    ctx: Ctx, issue: str, status: str, confidence: float, *, cause: str,
    parties: list[tuple[str, str | None]], refs: list[str], actions: list[str],
    lines: list[tuple[str, int, str | None]] | None = None,
    entities: dict[str, list[str]] | None = None, conflicts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ent = {"order_ids": [], "item_ids": [], "seller_ids": [], "payment_references": [],
           "shipment_ids": []}
    ent.update(entities or {})
    lines = lines or []
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": ctx.cid,
        "assessment": {"primary_issue": issue, "case_status": status,
                       "confidence": round(confidence, 2)},
        "affected_entities": {k: list(dict.fromkeys(v)) for k, v in ent.items()},
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause, "rank": 1}],
            "responsible_parties": [{"party_type": t, "party_id": i} for t, i in parties],
        },
        "evidence_refs": list(dict.fromkeys(refs)),
        "data_conflicts": conflicts or [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": brl(sum(a for _, a, _ in lines)),
            "refund_lines": [{"reason_code": r, "amount_brl": brl(a), "entity_id": e}
                             for r, a, e in lines if a > 0],
        },
        "resolution_actions": actions,
    }


def degrade(ctx: Ctx, reason: str, refs: list[str]) -> dict[str, Any]:
    """Not enough evidence to decide: no refund, low confidence, only refs really received."""
    order_ids = [ctx.order_id] if ctx.order_id else []
    return build_output(
        ctx, "insufficient_evidence", "needs_investigation", 0.35, cause=reason,
        parties=[("unknown", None)], refs=refs, actions=["ESCALATE_TO_MANUAL_REVIEW"],
        entities={"order_ids": order_ids},
    )


# ---------------------------------------------------------------------------------------
# Specialist agents. Each returns plain facts and ``refs`` it consumed.
# ---------------------------------------------------------------------------------------
async def policy_agent(ctx: Ctx, topic: str) -> dict[str, Any] | None:
    ctx.assign("policy-agent", f"POLICY_{topic.upper()}")
    ev = await ctx.fetch("policy-agent", "get_policy", topic=topic)
    if ev is not None:
        ctx.trace.emit(case_id=ctx.cid, event_type="policy_decided", actor="policy-agent",
                       decision_code=f"APPLY_{topic.upper()}", evidence_refs=[ev["evidence_ref"]])
    ctx.handoff("policy-agent", "POLICY_READY" if ev else "POLICY_UNAVAILABLE")
    return ev


async def payment_agent(ctx: Ctx) -> dict[str, Any] | None:
    ctx.assign("payment-agent", "ANALYZE_PAYMENTS")
    ev = await ctx.fetch("payment-agent", "get_payments", order_id=ctx.order_id)
    ctx.handoff("payment-agent", "PAYMENTS_READY" if ev else "PAYMENTS_UNAVAILABLE")
    return ev


async def item_agent(ctx: Ctx) -> dict[str, Any] | None:
    ctx.assign("item-agent", "LOOKUP_ITEMS")
    ev = await ctx.fetch("item-agent", "get_order_items", order_id=ctx.order_id)
    ctx.handoff("item-agent", "ITEMS_READY" if ev else "ITEMS_UNAVAILABLE")
    return ev


async def shipment_agent(ctx: Ctx) -> dict[str, Any] | None:
    ctx.assign("shipment-agent", "ANALYZE_SHIPMENT")
    ev = await ctx.fetch("shipment-agent", "get_shipment", order_id=ctx.order_id)
    ctx.handoff("shipment-agent", "SHIPMENT_READY" if ev else "SHIPMENT_UNAVAILABLE")
    return ev


async def refund_agent(ctx: Ctx) -> dict[str, Any] | None:
    ctx.assign("refund-agent", "ANALYZE_REFUNDS")
    ev = await ctx.fetch("refund-agent", "get_refunds", order_id=ctx.order_id)
    ctx.handoff("refund-agent", "REFUNDS_READY" if ev else "REFUNDS_UNAVAILABLE")
    return ev


def _items(ev: dict[str, Any]) -> list[dict[str, Any]]:
    return ev["data"].get("items") or []


def _payments(ev: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in (ev["data"].get("payments") or []) if p.get("status", "captured") == "captured"]


# ---------------------------------------------------------------------------------------
# Coordinator
# ---------------------------------------------------------------------------------------
async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    ctx = Ctx(case, gateway, trace)
    if not ctx.order_id:
        trace.emit(case_id=ctx.cid, event_type="task_assigned", actor="coordinator",
                   target="order-agent", decision_code="NO_ORDER_REFERENCED")
        trace.emit(case_id=ctx.cid, event_type="handoff", actor="order-agent",
                   target="coordinator", decision_code="ORDER_MISSING")
        out = degrade(ctx, "NO_ORDER_REFERENCED", [])
        return verify(ctx, out)

    # 1. Order agent -----------------------------------------------------------------
    ctx.assign("order-agent", "LOOKUP_ORDER")
    order = await ctx.fetch("order-agent", "get_order", order_id=ctx.order_id)
    if order is None:
        ctx.handoff("order-agent", "ORDER_UNAVAILABLE")
        return verify(ctx, degrade(ctx, "ORDER_SOURCE_UNREACHABLE", []))
    if not order["data"].get("found", True):
        ctx.handoff("order-agent", "ORDER_NOT_FOUND")
        out = degrade(ctx, "ORDER_NOT_FOUND", [order["evidence_ref"]])
        return verify(ctx, out)
    ctx.handoff("order-agent", "ORDER_FOUND")
    status = order["data"].get("order_status")

    # 2. Route by order state --------------------------------------------------------
    if status in ("canceled", "unavailable"):
        out = await _unfulfilled(ctx, order, status)
    else:
        out = await _fulfilled(ctx, order)
    return verify(ctx, out)


async def _unfulfilled(ctx: Ctx, order: dict[str, Any], status: str) -> dict[str, Any]:
    """Canceled / unavailable orders: refund state first, then money already captured."""
    oref = order["evidence_ref"]
    refunds_ev = await refund_agent(ctx)
    refunds = (refunds_ev["data"].get("refunds") or []) if refunds_ev else []
    if refunds_ev is None:
        return degrade(ctx, "REFUND_SOURCE_UNREACHABLE", [oref])

    failed = [r for r in refunds if r.get("status") == "failed"]
    pending = [r for r in refunds if r.get("status") == "pending"]
    if failed or pending:
        pol = await policy_agent(ctx, "refund_sla")
        prefs = [pol["evidence_ref"]] if pol else []
        received = _ts(ctx.case.get("received_at"))
        if failed:
            r = failed[0]
            amount = cents(r["amount"])
            return build_output(
                ctx, "refund_failed", "action_required", 0.95 if pol else 0.8,
                cause="REFUND_FAILED_AT_PAYMENT_PROVIDER",
                parties=[("payment_provider", None)],
                refs=[refunds_ev["evidence_ref"], *prefs],
                actions=["REISSUE_REFUND", "NOTIFY_CUSTOMER"],
                lines=[("REISSUE_FAILED_REFUND", amount, r["refund_id"])],
                entities={"order_ids": [ctx.order_id], "payment_references": [r["payment_reference"]]},
            )
        r = pending[0]
        expected = _ts(r.get("expected_by"))
        overdue = bool(received and expected and received > expected)
        return build_output(
            ctx, "refund_pending", "needs_investigation" if overdue else "no_action",
            0.6 if overdue else 0.95, cause="REFUND_BEYOND_SLA" if overdue else "REFUND_WITHIN_SLA",
            parties=[("platform", None)] if overdue else [("unknown", None)],
            refs=[refunds_ev["evidence_ref"], *prefs],
            actions=["ESCALATE_TO_MANUAL_REVIEW"] if overdue else ["INFORM_CUSTOMER_EXPECTED_DATE"],
            entities={"order_ids": [ctx.order_id], "payment_references": [r["payment_reference"]]},
        )

    # No refund yet: refund everything captured (policy: refund).
    items_ev = await item_agent(ctx) if status == "unavailable" else None
    pay_ev = await payment_agent(ctx)
    if pay_ev is None or (status == "unavailable" and items_ev is None):
        return degrade(ctx, "PAYMENT_SOURCE_UNREACHABLE", [oref])
    pol = await policy_agent(ctx, "refund")
    pays = _payments(pay_ev)
    if not pays:
        return degrade(ctx, "NO_CAPTURED_PAYMENT", [oref, pay_ev["evidence_ref"]])
    total = sum(cents(p["payment_value"]) for p in pays)
    refs = [oref, pay_ev["evidence_ref"]]
    sellers: list[str] = []
    item_ids: list[str] = []
    if items_ev is not None:
        refs.append(items_ev["evidence_ref"])
        sellers = [i["seller_id"] for i in _items(items_ev) if i.get("seller_id")]
        item_ids = [i["item_id"] for i in _items(items_ev)]
    if pol:
        refs.append(pol["evidence_ref"])
    issue = "canceled_order_paid" if status == "canceled" else "unavailable_order_paid"
    return build_output(
        ctx, issue, "action_required", 0.95 if pol else 0.8,
        cause="ORDER_CANCELED_AFTER_PAYMENT" if status == "canceled" else "ITEM_UNAVAILABLE_AFTER_PAYMENT",
        parties=[("platform", None)], refs=refs,
        actions=["REFUND_FULL_CAPTURED_AMOUNT", "NOTIFY_CUSTOMER"],
        lines=[("FULL_REFUND_" + status.upper(), total, ctx.order_id)],
        entities={"order_ids": [ctx.order_id], "payment_references": [p["payment_reference"] for p in pays],
                  "item_ids": item_ids, "seller_ids": sellers},
    )


async def _fulfilled(ctx: Ctx, order: dict[str, Any]) -> dict[str, Any]:
    """Shipped / delivered orders: payment anomalies first, then lateness, then the claim."""
    oref = order["evidence_ref"]
    pay_ev = await payment_agent(ctx)
    items_ev = await item_agent(ctx)
    ship_ev = await shipment_agent(ctx)
    if pay_ev is None or items_ev is None:
        return degrade(ctx, "PAYMENT_OR_ITEM_SOURCE_UNREACHABLE", [oref])
    pays = _payments(pay_ev)
    items = _items(items_ev)
    expected = sum(cents(i["price"]) + cents(i["freight_value"]) for i in items)
    total = sum(cents(p["payment_value"]) for p in pays)
    pay_refs = [r for r in (p["payment_reference"] for p in pays)]
    item_ids = [i["item_id"] for i in items]
    sellers = [i["seller_id"] for i in items if i.get("seller_id")]
    base = {"order_ids": [ctx.order_id], "payment_references": pay_refs, "item_ids": item_ids}

    # Payment agent verdict --------------------------------------------------------
    seen: dict[tuple[str, int], int] = {}
    dup_cents = 0
    dup_ref: str | None = None
    for p in sorted(pays, key=lambda x: x.get("payment_sequential", 0)):
        k = (p["authorization_id"], cents(p["payment_value"]))
        seen[k] = seen.get(k, 0) + 1
        if seen[k] > 1:
            dup_cents += k[1]
            dup_ref = p["payment_reference"]
    if pays and items and (dup_cents or total != expected):
        pol = await policy_agent(ctx, "payments")
        refs = [pay_ev["evidence_ref"], items_ev["evidence_ref"], *([pol["evidence_ref"]] if pol else [])]
        if dup_cents:
            return build_output(
                ctx, "duplicate_charge", "action_required", 0.95 if pol else 0.8,
                cause="DUPLICATE_CAPTURE_SAME_AUTHORIZATION", parties=[("payment_provider", None)],
                refs=refs, actions=["REFUND_DUPLICATE_CAPTURE", "NOTIFY_CUSTOMER"],
                lines=[("DUPLICATE_CAPTURE", dup_cents, dup_ref)], entities=base,
            )
        if total > expected:
            return build_output(
                ctx, "payment_mismatch", "action_required", 0.95 if pol else 0.8,
                cause="CAPTURED_TOTAL_EXCEEDS_ORDER_VALUE", parties=[("platform", None)],
                refs=refs, actions=["REFUND_OVERCHARGE", "NOTIFY_CUSTOMER"],
                lines=[("OVERCHARGE_DIFFERENCE", total - expected, ctx.order_id)], entities=base,
            )
        return degrade(ctx, "CAPTURED_TOTAL_BELOW_ORDER_VALUE", [oref, *refs])

    # Shipment agent verdict -------------------------------------------------------
    delivered = None
    estimated = None
    conflicts: list[dict[str, Any]] = []
    pol_ds = None
    ship_found = bool(ship_ev and ship_ev["data"].get("found", True) and ship_ev["data"].get("delivered_at"))
    if ship_found:
        sd = ship_ev["data"]
        delivered, estimated = sd.get("delivered_at"), sd.get("estimated_delivery_date")
        od, oe = order["data"].get("order_delivered_customer_date"), order["data"].get("order_estimated_delivery_date")
        if od != delivered or oe != estimated:
            pol_ds = await policy_agent(ctx, "data_sources")
            field_name = "delivered_at" if od != delivered else "estimated_delivery_date"
            conflicts.append({
                "field": field_name, "sources": ["order", "shipment"],
                "selected_source": "shipment" if pol_ds else None,
                "resolution_code": "SHIPMENT_TRACKING_AUTHORITATIVE" if pol_ds else "UNRESOLVED",
            })
    elif ship_ev is None and LATE_WORDS.search(ctx.case.get("customer_message", "")):
        return degrade(ctx, "SHIPMENT_SOURCE_UNREACHABLE", [oref, pay_ev["evidence_ref"]])

    late = bool(delivered and estimated and _day(delivered) > _day(estimated))
    if late and items:
        pol = await policy_agent(ctx, "late_delivery")
        sd = ship_ev["data"]
        handed = _ts(sd.get("handed_to_carrier_at"))
        limit = max(_ts(i["shipping_limit_date"]) for i in items)
        seller_fault = bool(handed and handed > limit)
        freight = sum(cents(i["freight_value"]) for i in items)
        refs = [oref, items_ev["evidence_ref"], ship_ev["evidence_ref"]]
        if pol:
            refs.append(pol["evidence_ref"])
        if pol_ds:
            refs.append(pol_ds["evidence_ref"])
        if seller_fault:
            issue, cause = "late_delivery_seller", "SELLER_HANDED_TO_CARRIER_AFTER_LIMIT"
            parties = [("seller", s) for s in dict.fromkeys(sellers)] or [("seller", None)]
        else:
            issue, cause = "late_delivery_logistics", "CARRIER_DELIVERED_AFTER_ESTIMATE"
            parties = [("logistics_provider", sd.get("carrier_id"))]
        return build_output(
            ctx, issue, "action_required", (0.95 if pol else 0.8) - (0.05 if conflicts else 0),
            cause=cause, parties=parties, refs=refs,
            actions=["REFUND_FREIGHT", "NOTIFY_CUSTOMER"],
            lines=[("LATE_DELIVERY_FREIGHT", freight, ctx.order_id)],
            entities={**base, "seller_ids": sellers, "shipment_ids": [sd["shipment_id"]]},
            conflicts=conflicts,
        )

    # Not late, payments consistent: split payment, or a claim that evidence contradicts.
    if len(pays) >= 2:
        pol = await policy_agent(ctx, "payments")
        refs = [pay_ev["evidence_ref"], items_ev["evidence_ref"], *([pol["evidence_ref"]] if pol else [])]
        return build_output(
            ctx, "valid_split_payment", "no_action", 0.95 if pol else 0.8,
            cause="CAPTURES_SUM_TO_ORDER_VALUE", parties=[("unknown", None)], refs=refs,
            actions=["EXPLAIN_SPLIT_PAYMENT_TO_CUSTOMER"], entities=base,
        )
    if ship_found and LATE_WORDS.search(ctx.case.get("customer_message", "")):
        pol = await policy_agent(ctx, "late_delivery")
        sd = ship_ev["data"]
        refs = [oref, ship_ev["evidence_ref"], *([pol["evidence_ref"]] if pol else [])]
        if pol_ds:
            refs.append(pol_ds["evidence_ref"])
        return build_output(
            ctx, "unsupported_claim", "no_action", 0.9 if pol else 0.75,
            cause="DELIVERED_ON_TIME_CLAIM_CONTRADICTED", parties=[("unknown", None)], refs=refs,
            actions=["REJECT_CLAIM_WITH_EVIDENCE"],
            entities={"order_ids": [ctx.order_id], "shipment_ids": [sd["shipment_id"]]},
            conflicts=conflicts,
        )
    return degrade(ctx, "NO_ANOMALY_FOUND", [oref])


# ---------------------------------------------------------------------------------------
# Verifier
# ---------------------------------------------------------------------------------------
def verify(ctx: Ctx, out: dict[str, Any]) -> dict[str, Any]:
    """Cross-check the draft; downgrade (never patch) on failure, then emit the verdict."""
    problems: list[str] = []
    fin = out["financial_resolution"]
    a = out["assessment"]
    if round(sum(line["amount_brl"] for line in fin["refund_lines"]), 2) != round(fin["recommended_refund_brl"], 2):
        problems.append("REFUND_SUM_MISMATCH")
    if a["case_status"] == "no_action" and fin["recommended_refund_brl"] > 0:
        problems.append("NO_ACTION_WITH_REFUND")
    if a["case_status"] == "action_required" and not out["resolution_actions"]:
        problems.append("ACTION_REQUIRED_WITHOUT_ACTION")
    if any(ref not in ctx.all_refs for ref in out["evidence_refs"]):
        problems.append("UNKNOWN_EVIDENCE_REF")
    if ctx.order_id and out["affected_entities"]["order_ids"] not in ([ctx.order_id], []):
        problems.append("ENTITY_MISMATCH")
    if a["primary_issue"] == "insufficient_evidence" and (a["confidence"] > 0.5 or fin["refund_lines"]):
        problems.append("INSUFFICIENT_EVIDENCE_NOT_LOW_CONFIDENCE")
    if not 0 <= a["confidence"] <= 1:
        problems.append("CONFIDENCE_OUT_OF_RANGE")

    if problems:
        refs = [r for r in out["evidence_refs"] if r in ctx.all_refs]
        out = degrade(ctx, "VERIFIER_" + problems[0], refs)
    ctx.trace.emit(
        case_id=ctx.cid, event_type="verification_completed", actor="verifier",
        decision_code="PASS" if not problems else ("DOWNGRADED_" + problems[0])[:80],
        evidence_refs=out["evidence_refs"][:20],
    )
    return out
