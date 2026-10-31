"""CME product roots for Phase 0 (Databento GLBX.MDP3)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProductConfig:
    root: str
    opt_group: str  # instrument definition `group` for options (e.g. EW = ES options)
    fut_parent: str  # e.g. ES.FUT for underlying futures
    option_multiplier: float  # contract multiplier for $ notional
    r: float = 0.05  # flat rate for Black-76 v0


PRODUCTS: dict[str, ProductConfig] = {
    "ES": ProductConfig(root="ES", opt_group="EW", fut_parent="ES.FUT", option_multiplier=50.0),
    "CL": ProductConfig(root="CL", opt_group="LO", fut_parent="CL.FUT", option_multiplier=1_000.0),
    # ZN: confirm opt_group in definitions before enabling
    # "ZN": ProductConfig(root="ZN", opt_group="OZ", fut_parent="ZN.FUT", option_multiplier=1_000.0),
}

DATASET = "GLBX.MDP3"
PRICE_SCALE = 1e-9  # Databento fixed-point prices

# CME ES options-on-futures use many `asset` roots (weeklies E1A…, EW3, quarterlies ES, …).
# Databento parent symbology: one `[asset].OPT` per root — full chain without ALL_SYMBOLS / ES.FUT tape.
# Regenerate from GLBX definitions: security_type==OOF and underlying ~ ^ES[A-Z0-9]{1,2}$
ES_OPTION_ASSETS: tuple[str, ...] = (
    "E1A",
    "E1B",
    "E1C",
    "E1D",
    "E2A",
    "E2B",
    "E2C",
    "E2D",
    "E3A",
    "E3B",
    "E3C",
    "E3D",
    "E4A",
    "E4B",
    "E4C",
    "E4D",
    "E5A",
    "E5B",
    "ES",
    "EW",
    "EW1",
    "EW2",
    "EW3",
    "EW4",
)


def es_option_parent_symbols() -> list[str]:
    return [f"{a}.OPT" for a in ES_OPTION_ASSETS]


def option_batch_symbols(root: str, coverage: str) -> tuple[str | list[str], str]:
    """Databento batch `symbols` + `stype_in` for option schemas."""
    root = root.upper()
    if coverage == "full":
        return "ALL_SYMBOLS", "raw_symbol"
    if coverage == "parent":
        return f"{PRODUCTS[root].root}.OPT" if root == "ES" else "LO.OPT", "parent"
    if coverage == "options":
        if root == "ES":
            return es_option_parent_symbols(), "parent"
        if root == "CL":
            return "LO.OPT", "parent"
        raise ValueError(f"No options coverage map for root {root}")
    raise ValueError(f"Unknown coverage: {coverage}")


def option_definition_groups(cfg: ProductConfig) -> frozenset[str]:
    """CME `group` on option definitions (historical ES batch uses ES, later EW)."""
    groups = {cfg.opt_group, cfg.root}
    if cfg.root == "ES":
        groups |= {"ES", "EW", "EZ"}
    if cfg.root == "CL":
        groups |= {"CL", "LO"}
    return frozenset(groups)
