"""Walk-forward backtesting: fit on the past, predict the next period, repeat.

No lookahead is possible because every fit uses a strict ``kickoff < as_of``
filter, and each period's as_of is the period start. The most recent season is
held out as an untouched test set and reported separately.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

import pandas as pd

from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.db import db, is_available
from engine.evaluate import EvaluationRecord, decide_status, market_metrics
from engine.logging_config import get_logger
from engine.markets import build_module, registered_factories
from engine.models.goal_model import GoalModel
from engine.value import OddsQuote, ValueBet, find_value_bets

log = get_logger(__name__)

# Friendly module names -> market names used in sql/schema.sql and odds data.
MODULE_TO_MARKET = {
    "match_result": "1x2", "goals": "ou_goals", "btts": "btts", "ou_corners": "ou_corners",
}
GOAL_MODULES = {"match_result", "goals", "btts"}


def _period_start(series: pd.Series, frequency: str) -> pd.Series:
    alias = "W" if frequency.startswith("W") else ("M" if frequency.startswith("M") else "D")
    naive = series.dt.tz_convert("UTC").dt.tz_localize(None)
    return naive.dt.to_period(alias).dt.start_time.dt.tz_localize("UTC")


def _season_start_year(series: pd.Series) -> pd.Series:
    """Extract the start year from labels like ``2024`` or ``2024-25``."""
    years = series.astype(str).str.extract(r"^(\d{4})", expand=False)
    return pd.to_numeric(years, errors="coerce")


def _quotes_for(odds: pd.DataFrame, match_ids: Iterable[Any]) -> list[OddsQuote]:
    if odds.empty:
        return []
    wanted = set(match_ids)
    return [
        OddsQuote(
            match_id=row.match_key, bookmaker=str(row.bookmaker), market=str(row.market),
            selection=str(row.selection), odds=float(row.odds),
            line=float(row.line) if pd.notna(row.line) else 0.0,
            is_closing=bool(row.is_closing),
        )
        for row in odds.itertuples(index=False)
        if row.match_key in wanted
    ]


def _build_modules(config: Config, model: GoalModel | None = None) -> dict[str, Any]:
    modules: dict[str, Any] = {}
    for name, factory in registered_factories().items():
        if name in GOAL_MODULES:
            try:
                modules[name] = factory(config, model=model)
            except TypeError:
                modules[name] = factory(config)
        else:
            modules[name] = factory(config)  # e.g. corners fits its own NB model
    return modules


def _outcome(market: str, selection: str, row: Any) -> bool | None:
    if market == "1x2":
        if pd.isna(row.home_goals) or pd.isna(row.away_goals):
            return None
        home, away = int(row.home_goals), int(row.away_goals)
        actual = "home" if home > away else ("away" if away > home else "draw")
        return selection == actual
    if market == "btts":
        if pd.isna(row.home_goals) or pd.isna(row.away_goals):
            return None
        both = int(row.home_goals) > 0 and int(row.away_goals) > 0
        return both if selection == "yes" else (not both if selection == "no" else None)
    if market in ("ou_goals", "ou_corners"):
        try:
            line = float(selection.rsplit("_", 1)[1])
        except (ValueError, IndexError):
            return None
        side = "home" if selection.startswith("home_") else ("away" if selection.startswith("away_") else None)
        is_over = selection.endswith(f"over_{line:g}")
        if market == "ou_corners":
            if side is not None:
                value = row.home_corners if side == "home" else row.away_corners
                if pd.isna(value):
                    return None
                total = int(value)
            else:
                if pd.isna(row.home_corners) or pd.isna(row.away_corners):
                    return None
                total = int(row.home_corners) + int(row.away_corners)
        else:
            if pd.isna(row.home_goals) or pd.isna(row.away_goals):
                return None
            if side == "home":
                total = int(row.home_goals)
            elif side == "away":
                total = int(row.away_goals)
            else:
                total = int(row.home_goals) + int(row.away_goals)
        return total > line if is_over else total < line
    return None


def _build_records(
    matches: pd.DataFrame,
    odds: pd.DataFrame,
    predictions: Mapping[Any, Mapping[str, Mapping[str, float]]],
    bets: Sequence[ValueBet],
    split: str = "validation",
) -> dict[str, list[EvaluationRecord]]:
    bet_keys = {(b.match_id, b.market, b.selection, float(b.line)): b for b in bets}
    rows_by_key = {row.match_key: row for row in matches.itertuples(index=False)}

    closing: dict[tuple[Any, str, str, float], float] = {}
    if not odds.empty:
        for row in odds[odds["is_closing"]].itertuples(index=False):
            closing[(row.match_key, str(row.market), str(row.selection), float(row.line))] = float(row.odds)

    result: dict[str, list[EvaluationRecord]] = defaultdict(list)
    if odds.empty:
        return result
    for (match_key, bookmaker, market, line, is_closing), group in odds.groupby(
        ["match_key", "bookmaker", "market", "line", "is_closing"]
    ):
        if bool(is_closing) or match_key not in rows_by_key:
            continue
        model_probs = predictions.get(match_key, {}).get(str(market), {})
        by_selection = {str(row.selection): float(row.odds) for row in group.itertuples(index=False)}
        if not by_selection:
            continue
        fair = {name: 1.0 / price for name, price in by_selection.items()}
        fair_total = sum(fair.values())
        fair = {name: value / fair_total for name, value in fair.items()} if fair_total else fair
        row = rows_by_key[match_key]
        for selection, price in by_selection.items():
            model_prob = model_probs.get(selection)
            if model_prob is None:
                continue
            won = _outcome(str(market), selection, row)
            if won is None:
                continue
            key = (match_key, str(market), selection, float(line))
            key_close = (match_key, str(market), selection, float(line))
            candidate = bet_keys.get(key)
            # find_value_bets already keeps one quote per selection. Only the
            # matching bookmaker/price may count as a bet, or n_bets is inflated
            # once per bookmaker that offered the same selection.
            selected = (
                candidate
                if candidate is not None
                and str(candidate.bookmaker) == str(bookmaker)
                and math.isclose(float(candidate.odds), float(price), rel_tol=0.0, abs_tol=1e-9)
                else None
            )
            result[str(market)].append(
                EvaluationRecord(
                    market=str(market), selection=selection, model_prob=float(model_prob),
                    market_prob=fair[selection], odds=price, won=bool(won),
                    closing_odds=closing.get(key_close),
                    stake_pct=float(selected.suggested_stake_pct) if selected else 0.0,
                    bet=selected is not None,
                    line=float(line), match_id=str(match_key), bookmaker=str(bookmaker),
                    edge=float(selected.edge) if selected else 0.0,
                    ev=float(selected.ev) if selected else 0.0,
                    split=split,
                )
            )
    return result


def _fit_and_predict(
    train: pd.DataFrame, fixtures: pd.DataFrame, odds: pd.DataFrame, config: Config,
    split: str = "validation",
) -> tuple[dict[str, list[EvaluationRecord]], list[ValueBet], dict[str, list[EvaluationRecord]]]:
    if len(fixtures) == 0:
        return {}, [], {}
    as_of = pd.Timestamp(fixtures["kickoff"].min())
    model = GoalModel(config)
    try:
        model.fit(train, as_of)
    except (ValueError, RuntimeError) as exc:
        log.debug("Skipping period at %s: %s", as_of.date(), exc)
        return {}, [], {}

    modules = _build_modules(config, model=model)
    for module in modules.values():
        try:
            module.fit(train, as_of)
        except (ValueError, RuntimeError) as exc:
            log.debug("Module %s skipped at %s: %s", module.name, as_of.date(), exc)
            continue

    predictions: dict[Any, dict[str, dict[str, float]]] = {}
    calibration: dict[str, list[EvaluationRecord]] = defaultdict(list)
    main_corner_line = config.corner_lines[0] if config.corner_lines else 9.5
    for row in fixtures.itertuples(index=False):
        fixture = {
            "home_team": row.home_team, "away_team": row.away_team,
            "kickoff": row.kickoff, "home_goals": row.home_goals, "away_goals": row.away_goals,
            "home_corners": row.home_corners, "away_corners": row.away_corners,
        }
        per_match: dict[str, dict[str, float]] = {}
        for name, module in modules.items():
            if not module.can_predict(fixture):
                continue
            try:
                per_match[MODULE_TO_MARKET.get(name, name)] = module.predict(fixture)
            except Exception as exc:
                log.warning("Prediction failed for %s / %s: %s", row.match_key, name, type(exc).__name__)
        if per_match:
            predictions[row.match_key] = per_match
        # Calibration is tracked even when the source CSVs have no such odds.
        for market, selection in (
            ("ou_corners", f"over_{main_corner_line:g}"), ("btts", "yes"),
        ):
            market_probs = per_match.get(market, {})
            if selection not in market_probs:
                continue
            won = _outcome(market, selection, row)
            if won is not None:
                probability = float(market_probs[selection])
                calibration[market].append(
                    EvaluationRecord(
                        market=market, selection=selection, model_prob=probability,
                        market_prob=probability, odds=2.0, won=bool(won), bet=False,
                    )
                )

    quotes = _quotes_for(odds, predictions.keys())
    statuses = {MODULE_TO_MARKET.get(name, name): "approved" for name in modules}
    bets = find_value_bets(predictions, quotes, statuses, config)
    records = _build_records(fixtures, odds, predictions, bets, split=split)
    return records, bets, calibration


def sync_holdout_status(metrics: Mapping[str, dict]) -> None:
    """Make nested held-out verdicts match the final market verdict.

    The walk-forward simulation temporarily treats every market as approved so
    hypothetical bets can be generated. That internal label must never survive
    into stored results for a rejected market.
    """
    for values in metrics.values():
        status = values.get("status")
        holdout = values.get("holdout")
        if isinstance(holdout, dict) and status:
            holdout["status"] = status


def _metrics_from(
    records: dict[str, list[EvaluationRecord]], statuses: dict[str, str], config: Config
) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for market, rows in records.items():
        metrics = market_metrics(rows, statuses.get(market, "experimental"))
        metrics["market"] = market
        result[market] = metrics
    return result


def walk_forward(
    history: pd.DataFrame,
    odds: pd.DataFrame,
    config: Config | None = None,
) -> dict[str, dict]:
    """Run the walk-forward validation + one held-out season test."""
    cfg = config or CONFIG
    frame = history.copy()
    frame["kickoff"] = pd.to_datetime(frame["kickoff"], utc=True, errors="coerce")
    frame = frame.dropna(subset=["kickoff", "home_team", "away_team"]).copy()
    finished = frame[frame["home_goals"].notna() & frame["away_goals"].notna()].copy()
    holdout_years = {
        int(str(value)[:4]) for value in cfg.holdout_seasons if str(value)[:4].isdigit()
    }
    is_holdout = _season_start_year(frame["season"]).isin(holdout_years)
    validation = frame[~is_holdout].copy()
    holdout = finished[is_holdout.reindex(finished.index, fill_value=False)].copy()

    records: dict[str, list[EvaluationRecord]] = defaultdict(list)
    calibration: dict[str, list[EvaluationRecord]] = defaultdict(list)
    pick_records: list[EvaluationRecord] = []
    if not validation.empty:
        validation["period"] = _period_start(validation["kickoff"], cfg.backtest_frequency)
        for period_start, group in validation.groupby("period", sort=True):
            train = validation[validation["kickoff"] < period_start]
            fixtures = group[group["home_goals"].notna() & group["away_goals"].notna()]
            if train.empty or fixtures.empty:
                continue
            period_records, _, period_calibration = _fit_and_predict(
                train, fixtures, odds, cfg, split="validation"
            )
            for market, rows in period_records.items():
                records[market].extend(rows)
                pick_records.extend(rows)
            for market, rows in period_calibration.items():
                calibration[market].extend(rows)
            log.info("Backtest period %s: %d fixtures", period_start.date(), len(fixtures))

    statuses = {MODULE_TO_MARKET.get(name, name): "approved" for name in registered_factories()}
    metrics = _metrics_from(records, statuses, cfg)
    for market, rows in calibration.items():
        if market in metrics:
            continue
        values = market_metrics(rows, "experimental")
        values["market"] = market
        values["detail"] = f"No historical {market} odds in source CSVs: calibration only."
        metrics[market] = values

    # Final untouched test season: fit once on all earlier data, evaluate once.
    if not holdout.empty:
        cutoff = pd.Timestamp(holdout["kickoff"].min())
        train = validation[validation["kickoff"] < cutoff]
        holdout_records, _, holdout_calibration = _fit_and_predict(
            train, holdout, odds, cfg, split="holdout"
        )
        for rows in holdout_records.values():
            pick_records.extend(rows)
        for market, rows in {**holdout_records, **holdout_calibration}.items():
            # A held-out season is a test, not a second approval. Never label
            # it "approved" before the combined validation + holdout verdict.
            holdout_metrics = market_metrics(rows, "experimental")
            holdout_metrics.pop("calibration", None)
            metrics.setdefault(market, {"market": market, "status": "experimental"})["holdout"] = holdout_metrics

    for market, values in metrics.items():
        values["status"] = decide_status(values)
        # A calibration-only market has no verified bookmaker odds in the
        # source CSVs. Report it as experimental with a warning instead of
        # pretending a calibration gap is a losing, bookmaker-backed strategy.
        if market in calibration and "calibration only" in str(values.get("detail") or ""):
            values["status"] = "experimental"
        log.info(
            "Market %s: %s (brier=%s logloss=%s baseline=%s bets=%s roi=%s)",
            market, values["status"], fmt(values.get("brier")), fmt(values.get("log_loss")),
            fmt(values.get("baseline_log_loss")), values.get("n_bets"), fmt(values.get("roi")),
        )
    sync_holdout_status(metrics)
    save_backtest_picks(pick_records, frame, cfg)
    save_market_status(metrics, cfg)
    return metrics


def fmt(value: object) -> str:
    return f"{float(value):.4f}" if value is not None else "n/a"


def save_backtest_picks(
    records: Iterable[EvaluationRecord],
    history: pd.DataFrame,
    config: Config | None = None,
) -> None:
    """Write a capped, recent sample of hypothetical walk-forward picks.

    These are not placed paper bets: every row is a simulation from a period
    whose model was fitted strictly before that period's kickoffs. A sample is
    kept from both the validation seasons and the held-out season so the UI can
    show honest historical picks without inventing data.
    """
    cfg = config or CONFIG
    meta = {str(row.match_key): row for row in history.itertuples(index=False)}

    def text(value: object) -> str:
        if value is None or (not isinstance(value, str) and pd.isna(value)):
            return ""
        return str(value)

    def number(value: object) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    rows: list[dict[str, Any]] = []
    for record in records:
        if not record.bet or record.won is None or record.match_id not in meta:
            continue
        match = meta[record.match_id]
        kickoff = getattr(match, "kickoff", "")
        if hasattr(kickoff, "isoformat"):
            kickoff = kickoff.isoformat()
        home_goals = number(getattr(match, "home_goals", None))
        away_goals = number(getattr(match, "away_goals", None))
        score = (
            f"{int(home_goals)}-{int(away_goals)}"
            if home_goals is not None and away_goals is not None else ""
        )
        rows.append({
            "id": (
                f"{record.split}|{record.match_id}|{record.market}|{record.selection}|"
                f"{record.line:g}|{record.bookmaker}|{record.odds:g}"
            ),
            "match_id": record.match_id,
            "league": text(getattr(match, "league_code", "")),
            "season": text(getattr(match, "season", "")),
            "kickoff": text(kickoff),
            "home_team": text(getattr(match, "home_team", "")),
            "away_team": text(getattr(match, "away_team", "")),
            "home_goals": home_goals,
            "away_goals": away_goals,
            "score": score,
            "market": record.market,
            "selection": record.selection,
            "line": record.line,
            "bookmaker": record.bookmaker,
            "odds": record.odds,
            "model_prob": record.model_prob,
            "market_prob": record.market_prob,
            "edge": record.edge,
            "ev": record.ev,
            "stake_pct": record.stake_pct,
            "won": bool(record.won),
            "closing_odds": record.closing_odds,
            "split": record.split,
            "simulated": True,
        })

    def recent(split: str, limit: int) -> list[dict[str, Any]]:
        subset = [row for row in rows if row["split"] == split]
        subset.sort(key=lambda row: row["kickoff"], reverse=True)
        return subset[:limit]

    limit = max(1, int(cfg.history_pick_limit))
    validation = recent("validation", limit)
    holdout = recent("holdout", limit)
    if validation and holdout:
        half = limit // 2
        picks = validation[:half] + holdout[:limit - half]
    else:
        picks = (validation or holdout)[:limit]
    picks.sort(key=lambda row: row["kickoff"], reverse=True)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "walk-forward backtest (simulated)",
        "note": "Hypothetical picks from a no-lookahead replay. Not placed bets, not guarantees.",
        "count": len(picks),
        "picks": picks,
    }
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (PROCESSED_DIR / "backtest_picks.json").write_text(
        json.dumps(payload, indent=2, default=str), encoding="utf-8"
    )
    log.info("Saved %d backtest picks locally", len(picks))


def save_market_status(metrics: Mapping[str, Mapping[str, Any]], config: Config | None = None) -> None:
    """Persist verdicts to Supabase, or to a local JSON file as a fallback."""
    cfg = config or CONFIG
    payload: list[dict[str, Any]] = []
    for market, values in metrics.items():
        detail = {k: v for k, v in values.items() if k not in {"market", "status"}}
        payload.append(
            {
                "market": market, "status": values["status"],
                "brier": values.get("brier"), "log_loss": values.get("log_loss"),
                "baseline_log_loss": values.get("baseline_log_loss"),
                "roi": values.get("roi"), "n_bets": values.get("n_bets"),
                "detail": json.dumps(detail, default=str),
            }
        )
    # Always refresh the local verdict file, even when Supabase is available:
    # the API and UI read it as a coherent companion to snapshot.json.
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (PROCESSED_DIR / "market_status.json").write_text(
        json.dumps({row["market"]: row for row in payload}, indent=2, default=str), encoding="utf-8"
    )
    log.info("Saved %d market verdicts locally", len(payload))
    if is_available(cfg):
        try:
            db(cfg).insert("market_status", payload, upsert=True, on_conflict="market")
            log.info("Saved %d market verdicts to Supabase", len(payload))
        except Exception as exc:
            log.warning("Could not save verdicts to Supabase: %s", type(exc).__name__)


def load_history_locally() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read the local CSV fallback produced by the importer.

    An empty frame tells ``main()`` to import history first; hosted runners do
    not carry these gitignored files between jobs.
    """
    matches_path = PROCESSED_DIR / "history_matches.csv"
    odds_path = PROCESSED_DIR / "history_odds.csv"
    if not matches_path.exists() or not odds_path.exists():
        return pd.DataFrame(), pd.DataFrame()
    return pd.read_csv(matches_path), pd.read_csv(odds_path)


def main() -> None:
    from engine.data.import_history import import_history

    matches, odds = load_history_locally()
    if matches.empty:
        stats = import_history()
        log.info("Import storage: %s", stats["storage"])
        matches, odds = load_history_locally()
    metrics = walk_forward(matches, odds)
    print("\n=== Market verdicts ===")
    for market, values in metrics.items():
        print(f"{market}: {values['status']} brier={fmt(values.get('brier'))} "
              f"logloss={fmt(values.get('log_loss'))} baseline={fmt(values.get('baseline_log_loss'))} "
              f"bets={values.get('n_bets')} roi={fmt(values.get('roi'))}")


if __name__ == "__main__":
    main()
