"""Multi-Node-Platzierung und Pre-Checkout-Kapazitaetspruefung fuer Shop & Hoster."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from config import settings
from models import Node, ShopPlan
from services.node_capacity import (
    allocatable_cpu_percent,
    allocatable_disk_gb,
    node_cpu_overcommit_factor,
    normalize_cpu_limit_percent,
    normalize_ram_mb,
    ram_headroom_mb,
    sum_allocated_cpu_percent,
    sum_allocated_disk_gb,
    sum_allocated_ram_mb,
    sum_reserved_shop_resources,
    sum_unpinned_reserved_shop_resources,
)

OFFLINE_NODE_STATUSES = frozenset(
    {"offline", "error", "unreachable", "maintenance", "draining"}
)


@dataclass(frozen=True)
class NodeCapacityCheck:
    node: Node
    fits: bool
    reason: str | None
    remaining_ram_mb: int | None
    remaining_cpu_percent: int | None
    remaining_disk_gb: int | None
    headroom_score: float


@dataclass(frozen=True)
class NodeAvailabilityEntry:
    node_id: int
    available: bool
    reason: str | None
    shop_surcharge_cents: int = 0


@dataclass(frozen=True)
class PlanAvailability:
    available: bool
    reason: str | None
    available_nodes: int
    max_ram_mb: int | None
    max_cpu: int | None
    nodes: tuple[NodeAvailabilityEntry, ...] = ()


def _reserved_ram_mb() -> int:
    return max(
        ram_headroom_mb(),
        int(getattr(settings, "host_reserved_ram_mb", 0) or 0),
    )


def evaluate_node_capacity(
    db: Session,
    node: Node,
    *,
    ram_mb: int | None = None,
    cpu_percent: int | None = None,
    disk_gb: int | None = None,
    cpu_overcommit_factor: float | None = None,
    exclude_order_id: int | None = None,
    include_pending_checkouts: bool = True,
) -> NodeCapacityCheck:
    status = (node.status or "").strip().lower()
    if status in OFFLINE_NODE_STATUSES:
        return NodeCapacityCheck(
            node=node,
            fits=False,
            reason="node_offline",
            remaining_ram_mb=0,
            remaining_cpu_percent=0,
            remaining_disk_gb=0,
            headroom_score=0.0,
        )

    res_ram, res_cpu, res_disk = sum_reserved_shop_resources(
        db,
        node.id,
        exclude_order_id=exclude_order_id,
        include_pending_checkouts=include_pending_checkouts,
    )
    ratios: list[float] = []

    remaining_ram: int | None = None
    total_ram = normalize_ram_mb(node.ram_total)
    if total_ram is not None:
        max_allocatable_ram = max(0, total_ram - _reserved_ram_mb())
        used_ram = sum_allocated_ram_mb(db, node.id) + res_ram
        remaining_ram = max(0, max_allocatable_ram - max(0, used_ram))
        if max_allocatable_ram > 0:
            ratios.append(remaining_ram / max_allocatable_ram)
        else:
            ratios.append(0.0)

    remaining_cpu: int | None = None
    if node.cpu_total is not None and float(node.cpu_total) > 0:
        effective_cpu_overcommit = node_cpu_overcommit_factor(node, cpu_overcommit_factor)
        used_cpu = sum_allocated_cpu_percent(db, node.id) + res_cpu
        remaining_cpu = allocatable_cpu_percent(
            node, used_cpu, overcommit_factor=effective_cpu_overcommit
        )
        cpu_budget = max(
            1, int(round(float(node.cpu_total) * 100.0 * effective_cpu_overcommit))
        )
        if remaining_cpu is not None:
            ratios.append(remaining_cpu / cpu_budget)

    remaining_disk: int | None = None
    if node.disk_total is not None:
        used_disk = sum_allocated_disk_gb(db, node.id) + res_disk
        remaining_disk = allocatable_disk_gb(node, used_disk)
        try:
            total_disk_gb = max(0, int(node.disk_total) // 1024)
        except (TypeError, ValueError):
            total_disk_gb = 0
        if remaining_disk is not None and total_disk_gb > 0:
            ratios.append(remaining_disk / total_disk_gb)

    reason: str | None = None
    fits = True
    if ram_mb is not None and int(ram_mb) > 0 and remaining_ram is not None and int(ram_mb) > remaining_ram:
        fits = False
        reason = "insufficient_node_ram"
    elif (
        cpu_percent is not None
        and int(cpu_percent) > 0
        and remaining_cpu is not None
        and int(cpu_percent) > remaining_cpu
    ):
        fits = False
        reason = "insufficient_node_cpu"
    elif disk_gb is not None and int(disk_gb) > 0 and remaining_disk is not None and int(disk_gb) > remaining_disk:
        fits = False
        reason = "insufficient_node_disk"

    headroom_score = (sum(ratios) / len(ratios)) if ratios else 0.5
    return NodeCapacityCheck(
        node=node,
        fits=fits,
        reason=reason,
        remaining_ram_mb=remaining_ram,
        remaining_cpu_percent=remaining_cpu,
        remaining_disk_gb=remaining_disk,
        headroom_score=headroom_score,
    )


def find_candidate_nodes(
    db: Session,
    *,
    ram_mb: int | None = None,
    cpu_percent: int | None = None,
    disk_gb: int | None = None,
    preferred_node_id: int | None = None,
    cpu_overcommit_factor: float | None = None,
    shop_only: bool = False,
    allow_overbooking: bool = False,
    exclude_order_id: int | None = None,
    include_pending_checkouts: bool = True,
) -> tuple[list[Node], str | None]:
    """Liefert passende Nodes in optimaler Platzierungsreihenfolge (Least-Loaded zuerst).

    Rueckgabe: ``(kandidaten, fehlercode)``.
    Sind noch gar keine Nodes in der Datenbank registriert und keine Node gepinnt,
    liefert die Funktion ``([], None)`` als Signal fuer den Single-Host-Fallback.
    """
    if preferred_node_id is not None:
        node = db.query(Node).filter(Node.id == preferred_node_id).first()
        if node is None:
            return [], "node_not_found"
        if shop_only and not allow_overbooking and not bool(getattr(node, "shop_enabled", True)):
            return [], "node_not_available_for_shop"
        check = evaluate_node_capacity(
            db,
            node,
            ram_mb=ram_mb,
            cpu_percent=cpu_percent,
            disk_gb=disk_gb,
            cpu_overcommit_factor=cpu_overcommit_factor,
            exclude_order_id=exclude_order_id,
            include_pending_checkouts=include_pending_checkouts,
        )
        if check.fits or (allow_overbooking and check.reason != "node_offline"):
            return [node], None
        return [], check.reason or "no_node_capacity"

    nodes = db.query(Node).order_by(Node.id.asc()).all()
    if not nodes:
        return [], None

    if shop_only:
        shop_nodes = [n for n in nodes if bool(getattr(n, "shop_enabled", True))]
        if shop_nodes:
            free_nodes = [
                n for n in shop_nodes if max(0, int(getattr(n, "shop_surcharge_cents", 0) or 0)) == 0
            ]
            if free_nodes:
                nodes = free_nodes
            elif allow_overbooking:
                nodes = shop_nodes
            else:
                return [], "node_selection_required"
        elif not allow_overbooking:
            return [], "node_not_available_for_shop"

    checks = [
        evaluate_node_capacity(
            db,
            n,
            ram_mb=ram_mb,
            cpu_percent=cpu_percent,
            disk_gb=disk_gb,
            cpu_overcommit_factor=cpu_overcommit_factor,
            exclude_order_id=exclude_order_id,
            include_pending_checkouts=include_pending_checkouts,
        )
        for n in nodes
    ]
    fitting = [c for c in checks if c.fits]
    if not fitting and allow_overbooking:
        fitting = [c for c in checks if c.reason != "node_offline"]
    if fitting:
        fitting.sort(
            key=lambda c: (
                c.headroom_score,
                c.remaining_ram_mb if c.remaining_ram_mb is not None else 1_000_000_000,
                c.remaining_cpu_percent if c.remaining_cpu_percent is not None else 1_000_000,
                -c.node.id,
            ),
            reverse=True,
        )
        return [c.node for c in fitting], None

    # Aussagekraeftigster Engpassgrund (Ressourcenengpass vor Offline).
    priorities = ("insufficient_node_cpu", "insufficient_node_ram", "insufficient_node_disk", "node_offline")
    reasons = [c.reason for c in checks if c.reason]
    dominant = next((p for p in priorities if p in reasons), None)
    return [], dominant or "no_node_capacity"


def check_plan_availability(
    db: Session,
    plan: ShopPlan,
    *,
    ram_mb: int | None = None,
    cpu_cores: int | None = None,
    disk_gb: int | None = None,
    preferred_node_id: int | None = None,
    shop_only: bool = True,
    exclude_order_id: int | None = None,
) -> PlanAvailability:
    if shop_only:
        from services import shop_lifecycle_settings_service

        if shop_lifecycle_settings_service.is_shop_overbooking_allowed(db):
            if plan.node_id is not None:
                pinned = db.query(Node).filter(Node.id == plan.node_id).first()
                if pinned is None:
                    return PlanAvailability(
                        available=False,
                        reason="node_not_found",
                        available_nodes=0,
                        max_ram_mb=0,
                        max_cpu=0,
                        nodes=(),
                    )
                if (getattr(pinned, "status", None) or "").strip().lower() in OFFLINE_NODE_STATUSES:
                    return PlanAvailability(
                        available=False,
                        reason="node_offline",
                        available_nodes=0,
                        max_ram_mb=0,
                        max_cpu=0,
                        nodes=(),
                    )
                if shop_only and not bool(getattr(pinned, "shop_enabled", True)):
                    return PlanAvailability(
                        available=False,
                        reason="node_not_available_for_shop",
                        available_nodes=0,
                        max_ram_mb=0,
                        max_cpu=0,
                        nodes=(),
                    )
                overbook_nodes = [pinned]
            else:
                all_overbook_nodes = db.query(Node).order_by(Node.id.asc()).all()
                online_nodes = [
                    n
                    for n in all_overbook_nodes
                    if (getattr(n, "status", None) or "").strip().lower() not in OFFLINE_NODE_STATUSES
                ]
                if all_overbook_nodes and not online_nodes:
                    return PlanAvailability(
                        available=False,
                        reason="node_offline",
                        available_nodes=0,
                        max_ram_mb=0,
                        max_cpu=0,
                        nodes=(),
                    )
                if shop_only:
                    shop_online = [
                        n for n in online_nodes if bool(getattr(n, "shop_enabled", True))
                    ]
                    overbook_nodes = shop_online if shop_online else online_nodes
                else:
                    overbook_nodes = online_nodes
                if not overbook_nodes:
                    return PlanAvailability(
                        available=False,
                        reason="node_not_available_for_shop" if shop_only else "no_nodes_configured",
                        available_nodes=0,
                        max_ram_mb=0,
                        max_cpu=0,
                        nodes=(),
                    )
            nodes_entries = tuple(
                NodeAvailabilityEntry(
                    node_id=node.id,
                    available=True,
                    reason=None,
                    shop_surcharge_cents=int(getattr(node, "shop_surcharge_cents", 0) or 0),
                )
                for node in overbook_nodes
            )
            return PlanAvailability(
                available=True,
                reason=None,
                available_nodes=len(nodes_entries),
                max_ram_mb=plan.ram_max_mb,
                max_cpu=plan.cpu_max,
                nodes=nodes_entries,
            )

    eff_ram = ram_mb if ram_mb is not None else plan.ram_included_mb
    eff_cpu_cores = cpu_cores if cpu_cores is not None else plan.cpu_included
    eff_disk = disk_gb if disk_gb is not None else getattr(plan, "disk_included_gb", None)
    cpu_percent = normalize_cpu_limit_percent(
        int(eff_cpu_cores) if eff_cpu_cores is not None else None
    )

    if plan.node_id is None:
        all_nodes = db.query(Node).order_by(Node.id.asc()).all()
        if not all_nodes:
            if preferred_node_id is not None:
                return PlanAvailability(
                    available=False,
                    reason="node_not_found",
                    available_nodes=0,
                    max_ram_mb=0,
                    max_cpu=0,
                    nodes=(),
                )
            return PlanAvailability(
                available=True,
                reason=None,
                available_nodes=0,
                max_ram_mb=plan.ram_max_mb,
                max_cpu=plan.cpu_max,
                nodes=(),
            )
        nodes = (
            [n for n in all_nodes if bool(getattr(n, "shop_enabled", True))]
            if shop_only
            else all_nodes
        )
        if not nodes:
            return PlanAvailability(
                available=False,
                reason="node_not_available_for_shop",
                available_nodes=0,
                max_ram_mb=0,
                max_cpu=0,
                nodes=(),
            )
    else:
        pinned = db.query(Node).filter(Node.id == plan.node_id).first()
        if pinned is None:
            return PlanAvailability(
                available=False,
                reason="node_not_found",
                available_nodes=0,
                max_ram_mb=0,
                max_cpu=0,
                nodes=(),
            )
        if shop_only and not bool(getattr(pinned, "shop_enabled", True)):
            return PlanAvailability(
                available=False,
                reason="node_not_available_for_shop",
                available_nodes=0,
                max_ram_mb=0,
                max_cpu=0,
                nodes=(),
            )
        nodes = [pinned]

    checks = [
        evaluate_node_capacity(
            db,
            node,
            ram_mb=eff_ram,
            cpu_percent=cpu_percent,
            disk_gb=eff_disk,
            exclude_order_id=exclude_order_id,
        )
        for node in nodes
    ]
    node_entries = tuple(
        NodeAvailabilityEntry(
            node_id=c.node.id,
            available=c.fits,
            reason=c.reason,
            shop_surcharge_cents=max(0, int(getattr(c.node, "shop_surcharge_cents", 0) or 0)),
        )
        for c in checks
    )

    priorities = ("insufficient_node_cpu", "insufficient_node_ram", "insufficient_node_disk", "node_offline")
    uses_percent_unit = (
        (plan.cpu_included is not None and int(plan.cpu_included) > 32)
        or (plan.cpu_max is not None and int(plan.cpu_max) > 32)
    )

    def _caps_from(subset: list[NodeCapacityCheck]) -> tuple[int | None, int | None]:
        online = [c for c in subset if c.reason != "node_offline"]
        ram_caps = [c.remaining_ram_mb for c in online if c.remaining_ram_mb is not None]
        cpu_caps = [
            (c.remaining_cpu_percent if uses_percent_unit else c.remaining_cpu_percent // 100)
            for c in online
            if c.remaining_cpu_percent is not None
        ]
        m_ram: int | None = max(ram_caps) if ram_caps else None
        if m_ram is not None and plan.ram_max_mb is not None:
            m_ram = min(m_ram, plan.ram_max_mb)
        m_cpu: int | None = max(cpu_caps) if cpu_caps else None
        if m_cpu is not None and plan.cpu_max is not None:
            m_cpu = min(m_cpu, plan.cpu_max)
        return m_ram, m_cpu

    if preferred_node_id is not None:
        if plan.node_id is not None and preferred_node_id != plan.node_id:
            m_ram, m_cpu = _caps_from(checks)
            return PlanAvailability(
                available=False,
                reason="node_not_allowed_for_plan",
                available_nodes=0,
                max_ram_mb=m_ram,
                max_cpu=m_cpu,
                nodes=node_entries,
            )
        selected = next((c for c in checks if c.node.id == preferred_node_id), None)
        if selected is None:
            m_ram, m_cpu = _caps_from(checks)
            return PlanAvailability(
                available=False,
                reason="node_not_available_for_shop",
                available_nodes=0,
                max_ram_mb=m_ram,
                max_cpu=m_cpu,
                nodes=node_entries,
            )
        m_ram, m_cpu = _caps_from([selected])
        return PlanAvailability(
            available=selected.fits,
            reason=None if selected.fits else (selected.reason or "no_node_capacity"),
            available_nodes=1 if selected.fits else 0,
            max_ram_mb=m_ram,
            max_cpu=m_cpu,
            nodes=node_entries,
        )

    m_ram, m_cpu = _caps_from(checks)
    if plan.node_id is None and shop_only:
        free_checks = [
            c for c in checks if max(0, int(getattr(c.node, "shop_surcharge_cents", 0) or 0)) == 0
        ]
        if not free_checks:
            return PlanAvailability(
                available=False,
                reason="node_selection_required",
                available_nodes=0,
                max_ram_mb=m_ram,
                max_cpu=m_cpu,
                nodes=node_entries,
            )
        target_checks = free_checks
    else:
        target_checks = checks

    fitting = [c for c in target_checks if c.fits]
    if fitting:
        online_free = [c for c in target_checks if c.reason != "node_offline"]
        if (
            plan.node_id is None
            and preferred_node_id is None
            and shop_only
            and len(online_free) > 1
        ):
            unpinned_ram, unpinned_cpu, unpinned_disk = sum_unpinned_reserved_shop_resources(
                db, exclude_order_id=exclude_order_id
            )
            pool_reason: str | None = None
            if (
                online_free
                and all(c.remaining_ram_mb is not None for c in online_free)
                and sum(c.remaining_ram_mb or 0 for c in online_free)
                < unpinned_ram + int(eff_ram or 0)
            ):
                pool_reason = "insufficient_node_ram"
            elif (
                online_free
                and all(c.remaining_cpu_percent is not None for c in online_free)
                and sum(c.remaining_cpu_percent or 0 for c in online_free)
                < unpinned_cpu + int(cpu_percent or 0)
            ):
                pool_reason = "insufficient_node_cpu"
            elif (
                online_free
                and eff_disk is not None
                and int(eff_disk) > 0
                and all(c.remaining_disk_gb is not None for c in online_free)
                and sum(c.remaining_disk_gb or 0 for c in online_free)
                < unpinned_disk + int(eff_disk)
            ):
                pool_reason = "insufficient_node_disk"
            if pool_reason is not None:
                return PlanAvailability(
                    available=False,
                    reason=pool_reason,
                    available_nodes=0,
                    max_ram_mb=m_ram,
                    max_cpu=m_cpu,
                    nodes=node_entries,
                )
        return PlanAvailability(
            available=True,
            reason=None,
            available_nodes=len(fitting),
            max_ram_mb=m_ram,
            max_cpu=m_cpu,
            nodes=node_entries,
        )

    reasons = [c.reason for c in target_checks if c.reason]
    dominant = next((p for p in priorities if p in reasons), "no_node_capacity")
    return PlanAvailability(
        available=False,
        reason=dominant,
        available_nodes=0,
        max_ram_mb=m_ram,
        max_cpu=m_cpu,
        nodes=node_entries,
    )
