"""Simulation engine for two-stage market-grid coupling, SCLOPF redispatch, Netzbooster siting, and AC verification."""
from de_grid.simulation.ac_audit import (
    AcAuditResult,
    H4MarginAuditComparison,
    run_h4_margin_audit,
    verify_dispatch_ac_pf,
)
from de_grid.simulation.copper_plate import (
    CopperPlateResult,
    PhysicalScreeningResult,
    compute_deterministic_marginal_costs,
    prepare_hourly_generator_bounds,
    screen_copper_plate_physics,
    solve_copper_plate,
)
from de_grid.simulation.redispatch_sclopf import (
    NetzboosterSite,
    NetzboosterVariant,
    SclopfScenarioResult,
    select_netzbooster_candidates,
    solve_redispatch_sclopf,
)

__all__ = [
    "AcAuditResult",
    "CopperPlateResult",
    "H4MarginAuditComparison",
    "NetzboosterSite",
    "NetzboosterVariant",
    "PhysicalScreeningResult",
    "SclopfScenarioResult",
    "compute_deterministic_marginal_costs",
    "prepare_hourly_generator_bounds",
    "run_h4_margin_audit",
    "screen_copper_plate_physics",
    "select_netzbooster_candidates",
    "solve_copper_plate",
    "solve_redispatch_sclopf",
    "verify_dispatch_ac_pf",
]
