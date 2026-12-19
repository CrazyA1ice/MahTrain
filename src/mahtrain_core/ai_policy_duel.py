"""M4.52 preregistered FULL-POLICY candidate versus Challenge duel (A/B).

The M4.47..M4.50 studies only forced ONE conditional pass/peng branch at an
already reached decision. They are NOT a policy-vs-policy full-game A/B.
This module is the reusable evaluation gate that M4.51's next research step
asked for: a frozen COMPLETE policy version is compared with the unchanged
live Challenge agent on brand-new unseen original shuffle clusters.

Design invariants
-----------------
* One original natural shuffle seed = ONE independent statistical cluster.
  The five/nine real games produced from it (one four-Challenge baseline
  plus one full game per rotated seat for each registered candidate) are
  correlated repeated measurements and are NEVER counted as independent.
* Every candidate is a COMPLETE MahjongAgent-compatible wrapper: all action
  surfaces (exchange, missing, claim/rob response, own kong, discard) are
  defined by delegation to Challenge plus only the candidate's declared,
  frozen, actor-visible-only override. No candidate receives the hidden
  wall, opponents' concealed hands or any private engine state.
* Candidates are reference policies explicitly NOT claimed to be stronger.
  Nothing is promoted to the online Challenge policy by this experiment.
* Seed provenance is fail-closed: the M4.51 audit gate report (no-promotion
  recommendation) must verify, and the evaluation seed range must be
  disjoint from every registered historical private plan (M4.34..M4.50).
* Results are atomically saved per completed original shuffle (SHA-256), so
  `--resume` reuses only complete audited clusters. The SAFE summary holds
  aggregates only: no seeds, tiles, hands, walls, paths or hashes.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import inspect
import json
from math import isfinite
from pathlib import Path
from random import Random
from statistics import mean
from time import perf_counter_ns
from typing import Any, Mapping

from .ai import MahjongAgent
from .ai_pong_evidence_gate import PROTOCOL as M451_PROTOCOL, load_safe_json
from .ai_pong_pass_replication import _percentile
from .ai_selfplay_counterfactual import (
    KONG_BASE, MAX_ACTIONS, _agents, _ledger, _opening,
)
from .ai_selfplay_local_batch import _get_json, _private_location
from .ai_shadow_headtohead import _paired_digest, _write_atomic
from .ai_tournament import _take_action
from .four_player import FourPlayerOpening

PROTOCOL = "m452_preregistered_full_policy_vs_challenge_duel_v1"
SHARD_PROTOCOL = "m452_full_policy_duel_original_shuffle_cluster_v1"
PLAN = "PRIVATE_policy_duel_plan.json"
SHARD_DIR = "PRIVATE_policy_duel_seed_clusters"
SUMMARY = "safe_policy_duel_summary.json"
MAX_EVAL_SEEDS = 100
MIN_INDEPENDENT_SEEDS_FOR_EXPLORATORY_INTERVAL = 20
BOOTSTRAP_RESAMPLES = 4096
BOOTSTRAP_RANDOM_SEED = 452
MAX_CANDIDATES = 2
COMPONENTS = ("win", "kong", "exhaustive")
WIN_KINDS = ("ron", "self_draw", "rob_kong")
LATENCY_METHODS = ("exchange", "missing", "response", "kong", "discard")
OBSERVER_POLICY = "challenge_observed_baseline"
M451_EXPECTED_NEXT_METHOD = (
    "PREDECLARE_FULL_GAME_POLICY_VS_POLICY_HEAD_TO_HEAD_WITH_UNSEEN_SHUFFLE_CLUSTERS"
)
M451_HOLD_DECISION = "HOLD_CURRENT_CHALLENGE_POLICY_NO_PROMOTION"

# Frozen, interpretable reference candidates. They are NOT trained on any
# evaluation outcome and NOT claimed to be stronger than Challenge. Each is a
# complete policy: every action surface is either delegated unchanged to
# Challenge or covered by the declared override below.
CANDIDATE_REGISTRY: dict[str, dict[str, Any]] = {
    "identity_calibration_v1": {
        "policy_family": "challenge_identical_zero_change_calibration",
        "declared_changed_action_surfaces": [],
        "declared_kept_action_surfaces": [
            "exchange", "missing", "claim_hu", "claim_ming_gang", "claim_peng",
            "rob_kong_response", "own_kong", "discard",
        ],
        "override_rule": "none; every action is exactly the Challenge decision",
        "uses_only_actor_own_view": True,
        "fitted_on_evaluation_outcomes": False,
        "strength_improvement_claimed": False,
        "online_promotion_allowed": False,
    },
    "pass_peng_reference_v1": {
        "policy_family": "challenge_except_every_legal_peng_choice_becomes_pass",
        "declared_changed_action_surfaces": ["claim_peng_to_pass"],
        "declared_kept_action_surfaces": [
            "exchange", "missing", "claim_hu", "claim_ming_gang", "claim_pass",
            "rob_kong_response", "own_kong", "discard",
        ],
        "override_rule": (
            "when Challenge would answer peng in a claim window, answer pass; "
            "all other responses and every other action stay Challenge"
        ),
        "uses_only_actor_own_view": True,
        "fitted_on_evaluation_outcomes": False,
        "strength_improvement_claimed": False,
        "online_promotion_allowed": False,
    },
    "always_peng_reference_v1": {
        "policy_family": "challenge_except_legal_peng_after_challenge_pass",
        "declared_changed_action_surfaces": ["claim_pass_to_peng"],
        "declared_kept_action_surfaces": [
            "exchange", "missing", "claim_hu", "claim_ming_gang", "claim_peng",
            "verified_tian_ting_preserving_pass", "rob_kong_response",
            "own_kong", "discard",
        ],
        "override_rule": (
            "when Challenge would answer pass while peng is legal and the "
            "seat has no verified Tian Ting eligibility, answer peng; "
            "Challenge hu/ming_gang/peng/pass-elsewhere and every other action stay"
        ),
        "uses_only_actor_own_view": True,
        "fitted_on_evaluation_outcomes": False,
        "strength_improvement_claimed": False,
        "online_promotion_allowed": False,
    },
}

REQUIRED_COUNTERS = (
    "exchange_calls", "missing_calls", "response_calls", "rob_windows",
    "legal_peng_windows", "delegate_peng_windows",
    "delegate_pass_with_legal_peng_windows",
    "tian_ting_preserved_pass_windows", "kong_calls", "kong_option_windows",
    "discard_calls", "claim_peng_to_pass_overrides",
    "claim_pass_to_peng_overrides",
)
_CALL_COUNTER_FOR_METHOD = {
    "exchange": "exchange_calls",
    "missing": "missing_calls",
    "response": "response_calls",
    "kong": "kong_calls",
    "discard": "discard_calls",
}
_GAME_RESULT_KEYS = (
    "phase", "official_net_by_seat", "win_points_by_seat",
    "kong_points_by_seat", "exhaustive_points_by_seat",
    "win_events_by_seat", "win_kinds_by_seat",
)

# Registered historical private plans. Their seed intervals are EXCLUDED from
# every new duel evaluation. Only the plan provenance fields are read; no
# historical outcome is used for fitting or pooled into a new estimate.
HISTORY_PLANS: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("m434-smoke", "PRIVATE_plan.json",
     "m434_local_resumable_independent_seed_clusters_v1",
     "nested:m434", "", ""),
    ("m437-shadow-2", "PRIVATE_frozen_benchmark_plan.json",
     "m436_frozen_shadow_four_seat_real_net_benchmark_v1",
     "field:private_evaluation_seed_start:private_eval_original_shuffle_count", "", ""),
    ("m439-actor-2", "PRIVATE_actor_diagnostic_plan.json",
     "m439_actor_only_frozen_shadow_real_decision_diagnostics_v1",
     "field:private_eval_seed_start:private_eval_seed_count", "", ""),
    ("m441-guarded-2", "PRIVATE_guard_trial_plan.json",
     "m441_preregistered_fresh_shuffle_shadow_guard_trial_v1",
     "field:private_seed_start:original_shuffle_clusters", "", ""),
    ("m442-safe-ties-2", "PRIVATE_challenge_tie_probe_plan.json",
     "m442_fresh_original_shuffle_challenge_safe_tie_opportunities_v1",
     "field:private_original_seed_start:independent_seed_clusters", "", ""),
    ("m443-safe-tie-2", "PRIVATE_safe_tie_policy_plan.json",
     "m443_independent_shuffle_safe_tie_risk_fan_policy_v1",
     "field:private_new_shuffle_start:private_independent_shuffle_count", "", ""),
    ("m444-call-frontier-2", "PRIVATE_call_frontier_plan.json",
     "m444_new_seed_challenge_claim_kong_action_frontier_v1",
     "field:private_original_shuffle_start:private_original_shuffle_count", "", ""),
    ("m445-pong-2", "PRIVATE_pong_threshold_plan.json",
     "m445_new_shuffle_equal_shanten_plus1or2_peng_pilot_v1",
     "field:private_original_shuffle_start:private_original_shuffle_count", "", ""),
    ("m446-pong-20", "PRIVATE_m446_frozen_expansion_plan.json",
     "m446_locked_m445_new_20_independent_shuffle_expansion_v1",
     "field:private_original_shuffle_start:private_new_original_shuffle_clusters", "", ""),
    ("m447-pong-pass-8", "PRIVATE_m447_pass_peng_branch_plan.json",
     "m447_first_natural_challenge_pass_peng_matched_branch_v1",
     "field:private_natural_shuffle_start:private_independent_shuffle_count", "", ""),
    ("m448-pong-pass-24", "PRIVATE_m448_precommitted_24_shuffle_plan.json",
     "m448_locked_m447_first_pass_peng_new_24_shuffle_replication_v1",
     "field:private_natural_seed_start:private_original_seed_count", "", ""),
    ("m449-pong-strata-24", "PRIVATE_m449_actor_only_strata_plan.json",
     "m449_actor_visible_first_pass_peng_precommitted_strata_v1",
     "field:private_seed_start:independent_natural_shuffles", "", ""),
    ("m450-phase-48", "PRIVATE_m450_phase_confirmation_plan.json",
     "m450_new_shuffles_predeclared_middle_vs_early_peng_pass_v1",
     "field:private_seed_start:independent_original_shuffle_count", "", ""),
)


def _frozen_source_digest() -> str:
    return sha256(
        Path(inspect.getfile(DuelCandidateAgent)).read_bytes()
    ).hexdigest()


def verify_m451_gate(gate_report: Path) -> dict[str, Any]:
    """Fail-closed: only proceed under the audited HOLD/no-promotion gate."""
    report = load_safe_json(Path(gate_report))
    if report.get("protocol") != M451_PROTOCOL:
        raise ValueError("M4.52 requires the authentic M4.51 gate protocol")
    if report.get("recommendation") != M451_HOLD_DECISION:
        raise ValueError("M4.51 gate does not hold the current Challenge policy")
    if report.get("formal_candidate_full_game_ab_evaluation_provided") is not False:
        raise ValueError("M4.51 gate must not already claim a full-game A/B")
    if report.get("next_research_method") != M451_EXPECTED_NEXT_METHOD:
        raise ValueError("M4.51 gate next research method mismatch")
    if report.get("m449_midwall_claim_not_independently_supported") is not True:
        raise ValueError("M4.51 gate falsified mid-wall claim evidence missing")
    return {
        "gate_protocol_verified": True,
        "gate_recommendation": M451_HOLD_DECISION,
    }


def _history_range(folder: Path, row: tuple[str, str, str, str, str, str]
                   ) -> tuple[int, int]:
    _, filename, protocol, extractor, _, _ = row
    plan = _get_json(folder / filename)
    if extractor == "nested:m434":
        inner = plan.get("private_reproduction_plan")
        if type(inner) is not dict or inner.get("protocol") != protocol:
            raise ValueError("historical nested M4.34 plan invalid")
        start = inner.get("seed_start")
        train = inner.get("train_seeds")
        holdout = inner.get("holdout_seeds")
        if (type(start) is not int or type(train) is not int or
                type(holdout) is not int or start < 0 or train < 1 or holdout < 1):
            raise ValueError("historical M4.34 plan seed fields invalid")
        count = train + holdout
    else:
        if plan.get("protocol") != protocol:
            raise ValueError("historical private plan protocol mismatch: " + folder.name)
        kind, start_key, count_key = extractor.split(":")
        if kind != "field":
            raise ValueError("unknown historical extractor")
        start = plan.get(start_key)
        count = plan.get(count_key)
        if type(start) is not int or type(count) is not int or start < 0 or count < 1:
            raise ValueError("historical private plan seed fields invalid: " + folder.name)
    if start + count > 2**32:
        raise ValueError("historical private seed interval out of range")
    return start, start + count


def registered_history_ranges(history_root: Path) -> list[tuple[str, int, int]]:
    root = _private_location(Path(history_root))
    ranges = []
    for row in HISTORY_PLANS:
        folder = root / row[0]
        if not folder.is_dir():
            raise ValueError(
                "registered historical private plan folder missing: " + row[0]
            )
        start, end = _history_range(folder, row)
        ranges.append((row[0], start, end))
    return ranges


def validate_fresh_seed_plan(history_root: Path, seed_start: int, seeds: int) -> None:
    """Reject any overlap with registered history or M4.51's no-go history."""
    if (type(seed_start) is not int or type(seeds) is not int or
            not 0 <= seed_start < 2**32 or
            not 1 <= seeds <= MAX_EVAL_SEEDS or seed_start + seeds > 2**32):
        raise ValueError("duel evaluation seeds must be bounded positive uint32")
    for name, start, end in registered_history_ranges(history_root):
        if not (seed_start + seeds <= start or seed_start >= end):
            raise ValueError(
                "duel evaluation shuffles overlap registered historical seeds: " + name
            )


def normalize_candidates(candidates: Any) -> tuple[str, ...]:
    if isinstance(candidates, str):
        candidates = tuple(part.strip() for part in candidates.split(",") if part.strip())
    if not isinstance(candidates, (list, tuple)) or not 1 <= len(candidates) <= MAX_CANDIDATES:
        raise ValueError("duel requires one or two registered candidate ids")
    result = tuple(candidates)
    if any(type(cid) is not str or cid not in CANDIDATE_REGISTRY for cid in result):
        raise ValueError("unregistered duel candidate id")
    if len(set(result)) != len(result):
        raise ValueError("duplicate duel candidate id")
    if "identity_calibration_v1" in result and result != ("identity_calibration_v1",):
        raise ValueError("identity calibration cannot be mixed with other candidates")
    return result


class DuelCandidateAgent:
    """Complete actor-visible policy wrapper used for BOTH roles in the duel.

    OBSERVER_POLICY is the unchanged Challenge agent wrapped with identical
    telemetry, used in the common baseline game and for the three non-candidate
    seats. Each registered candidate delegates every action to its own
    Challenge instance (same seed/seat RNG) and may only replace the declared
    own-view claim response. No game object or hidden state is ever supplied.
    """

    def __init__(self, policy_id: str, *, seed: int, seat: int) -> None:
        if (type(seed) is not int or not 0 <= seed < 2**32 or
                type(seat) is not int or seat not in range(4)):
            raise ValueError("invalid duel agent seat/seed")
        if policy_id != OBSERVER_POLICY and policy_id not in CANDIDATE_REGISTRY:
            raise ValueError("unregistered duel policy id")
        self.policy_id = policy_id
        self.level = (
            OBSERVER_POLICY if policy_id == OBSERVER_POLICY
            else "policy_duel_candidate"
        )
        self.seat = seat
        self._delegate = MahjongAgent("challenge", seed=seed, seat=seat)
        self._counters = {name: 0 for name in REQUIRED_COUNTERS}
        self._latency: dict[str, list[int]] = {name: [] for name in LATENCY_METHODS}

    def exchange(self, view: Mapping[str, Any]) -> list[str]:
        start = perf_counter_ns()
        choice = self._delegate.exchange(view)
        elapsed = perf_counter_ns() - start
        self._counters["exchange_calls"] += 1
        self._latency["exchange"].append(int(elapsed))
        return choice

    def missing(self, view: Mapping[str, Any]) -> str:
        start = perf_counter_ns()
        choice = self._delegate.missing(view)
        elapsed = perf_counter_ns() - start
        self._counters["missing_calls"] += 1
        self._latency["missing"].append(int(elapsed))
        return choice

    def response(self, view: Mapping[str, Any], *, rob: bool = False) -> str:
        start = perf_counter_ns()
        original = self._delegate.response(view, rob=rob)
        counters = self._counters
        counters["response_calls"] += 1
        options = view["rob_options"] if rob else view["claim_options"]
        if original not in options:
            raise RuntimeError("challenge delegate returned an illegal response")
        if rob:
            counters["rob_windows"] += 1
            chosen = original
        else:
            if "peng" in options:
                counters["legal_peng_windows"] += 1
            if original == "peng":
                counters["delegate_peng_windows"] += 1
            if original == "pass" and "peng" in options:
                counters["delegate_pass_with_legal_peng_windows"] += 1
            tian_eligible = (view.get("tian_ting") or {}).get("eligible") is True
            if tian_eligible and original == "pass" and "peng" in options:
                counters["tian_ting_preserved_pass_windows"] += 1
            chosen = original
            if self.policy_id == "pass_peng_reference_v1":
                if original == "peng":
                    chosen = "pass"
                    counters["claim_peng_to_pass_overrides"] += 1
            elif self.policy_id == "always_peng_reference_v1":
                if original == "pass" and "peng" in options and not tian_eligible:
                    chosen = "peng"
                    counters["claim_pass_to_peng_overrides"] += 1
        if chosen not in options:
            raise RuntimeError("duel candidate selected an illegal response")
        elapsed = perf_counter_ns() - start
        self._latency["response"].append(int(elapsed))
        return chosen

    def kong(self, view: Mapping[str, Any]) -> dict[str, str] | None:
        start = perf_counter_ns()
        choice = self._delegate.kong(view)
        elapsed = perf_counter_ns() - start
        self._counters["kong_calls"] += 1
        if view.get("kong_options"):
            self._counters["kong_option_windows"] += 1
        self._latency["kong"].append(int(elapsed))
        return choice

    def discard(self, view: Mapping[str, Any]) -> str:
        start = perf_counter_ns()
        choice = self._delegate.discard(view)
        elapsed = perf_counter_ns() - start
        self._counters["discard_calls"] += 1
        self._latency["discard"].append(int(elapsed))
        return choice

    def telemetry(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "counters": dict(self._counters),
            "latency_ns_by_method": {
                name: list(values) for name, values in self._latency.items()
            },
        }


def _play_full_game(seed: int, seat_policies: Mapping[int, str]) -> dict[str, Any]:
    """Play one complete authoritative four-seat game and return raw results."""
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("invalid duel full-game seed")
    if any(type(seat) is not int or seat not in range(4) for seat in seat_policies):
        raise ValueError("invalid duel seat assignment")
    game = FourPlayerOpening(seed, kong_base=KONG_BASE, legacy_bugang_cash=False)
    agents: dict[int, DuelCandidateAgent] = {}
    for seat in range(4):
        policy = seat_policies.get(seat, OBSERVER_POLICY)
        if policy not in CANDIDATE_REGISTRY and policy != OBSERVER_POLICY:
            raise ValueError("seat assigned an unregistered duel policy")
        agents[seat] = DuelCandidateAgent(policy, seed=seed, seat=seat)
    frames: list[dict[str, Any]] = []
    _opening(game, agents, frames)
    trace: list[dict[str, Any]] = []
    durations: dict[str, list[float]] = defaultdict(list)
    for _ in range(MAX_ACTIONS):
        if game.phase in ("finished", "wall_exhausted"):
            break
        _take_action(game, agents, trace, durations)
        if len(trace) > 4:
            trace.clear()
    else:
        raise RuntimeError("duel game exceeded complete action budget")
    payouts = [_ledger(game, seat) for seat in range(4)]
    nets = [row["official_net"] for row in payouts]
    wins = [row["win_points"] for row in payouts]
    kongs = [row["kong_points"] for row in payouts]
    draws = [row["exhaustive_points"] for row in payouts]
    if (sum(nets) != 0 or sum(wins) != 0 or sum(kongs) != 0 or
            sum(draws) != 0 or any(nets[s] != wins[s] + kongs[s] + draws[s]
                                   for s in range(4))):
        raise RuntimeError("duel terminal authoritative balances not zero-sum")
    board = game.public_state()
    win_events = [0, 0, 0, 0]
    win_kinds = [{kind: 0 for kind in WIN_KINDS} for _ in range(4)]
    for event in board["winners"]:
        seat, kind = event.get("seat"), event.get("kind")
        if type(seat) is not int or seat not in range(4) or kind not in WIN_KINDS:
            raise RuntimeError("unexpected terminal winner event in duel game")
        win_events[seat] += 1
        win_kinds[seat][kind] += 1
    if any(x not in (0, 1) for x in win_events):
        raise RuntimeError("a seat cannot win more than once in blood battle")
    if [bool(x) for x in board["won"]] != [x > 0 for x in win_events]:
        raise RuntimeError("terminal won flags disagree with winner events")
    if (game.phase == "finished" and sum(win_events) != 3) or (
            game.phase == "wall_exhausted" and sum(win_events) >= 3):
        raise RuntimeError("terminal phase disagrees with winner count")
    return {
        "phase": game.phase,
        "official_net_by_seat": nets,
        "win_points_by_seat": wins,
        "kong_points_by_seat": kongs,
        "exhaustive_points_by_seat": draws,
        "win_events_by_seat": win_events,
        "win_kinds_by_seat": win_kinds,
        "agent_telemetry": {
            str(seat): agents[seat].telemetry() for seat in range(4)
        },
    }


def _one_original_shuffle(seed: int, candidates: tuple[str, ...],
                          reverse: bool = False) -> dict[str, Any]:
    """One untouched natural shuffle -> 1 baseline + 4 seat games/candidate.

    `reverse` only alternates which role runs first (warm-cache latency
    fairness); game results are deterministic and independent of that order.
    """
    def run_candidates() -> dict[str, list[dict[str, Any]]]:
        return {
            cid: [
                {"seat": seat, "candidate_game": _play_full_game(seed, {seat: cid})}
                for seat in range(4)
            ]
            for cid in candidates
        }

    if reverse:
        candidate_games = run_candidates()
        baseline = _play_full_game(seed, {})
    else:
        baseline = _play_full_game(seed, {})
        candidate_games = run_candidates()
    return {
        "private_original_shuffle_seed": seed,
        "complete_authoritative_games": 1 + 4 * len(candidates),
        "same_natural_shuffle_all_games": True,
        "declared_candidates": list(candidates),
        "baseline": baseline,
        "candidate_games": candidate_games,
        "no_online_promotion": True,
    }


_WARMED = False


def _warm_engine_caches() -> None:
    """Warm process-global rule/efficiency LRU caches with a throwaway game.

    Its seed is not an evaluation seed and its results are discarded; it
    exists only so the first measured cluster is not systematically slower.
    """
    global _WARMED
    if _WARMED:
        return
    _play_full_game(0, {})
    _WARMED = True


def _require_int(value: Any, name: str) -> int:
    if type(value) is not int:
        raise ValueError("duel ledger field must be int: " + name)
    return value


def _audit_telemetry(telemetry: Any, expected_policy: str) -> int:
    if (type(telemetry) is not dict or
            set(telemetry) != {"policy_id", "counters", "latency_ns_by_method"} or
            telemetry["policy_id"] != expected_policy):
        raise ValueError("duel telemetry policy mismatch or malformed")
    counters = telemetry["counters"]
    latency = telemetry["latency_ns_by_method"]
    if type(counters) is not dict or set(counters) != set(REQUIRED_COUNTERS):
        raise ValueError("duel telemetry counters malformed")
    for name in REQUIRED_COUNTERS:
        if type(counters[name]) is not int or counters[name] < 0:
            raise ValueError("duel telemetry counter must be nonnegative int")
    if type(latency) is not dict or set(latency) != set(LATENCY_METHODS):
        raise ValueError("duel telemetry latency methods malformed")
    for method in LATENCY_METHODS:
        samples = latency[method]
        if (type(samples) is not list or
                len(samples) != counters[_CALL_COUNTER_FOR_METHOD[method]] or
                any(type(x) is not int or x <= 0 or x > 10**13 for x in samples)):
            raise ValueError("duel telemetry latency samples inconsistent")
    if (counters["rob_windows"] > counters["response_calls"] or
            counters["legal_peng_windows"] > counters["response_calls"] - counters["rob_windows"] or
            counters["delegate_peng_windows"] > counters["legal_peng_windows"] or
            counters["delegate_pass_with_legal_peng_windows"] >
                counters["legal_peng_windows"] - counters["delegate_peng_windows"] or
            counters["tian_ting_preserved_pass_windows"] >
                counters["delegate_pass_with_legal_peng_windows"] or
            counters["kong_option_windows"] > counters["kong_calls"]):
        raise ValueError("duel telemetry opportunity counts impossible")
    peng_to_pass = counters["claim_peng_to_pass_overrides"]
    pass_to_peng = counters["claim_pass_to_peng_overrides"]
    if expected_policy in (OBSERVER_POLICY, "identity_calibration_v1"):
        expected_pp, expected_ap = 0, 0
    elif expected_policy == "pass_peng_reference_v1":
        expected_pp, expected_ap = counters["delegate_peng_windows"], 0
    elif expected_policy == "always_peng_reference_v1":
        expected_pp = 0
        expected_ap = (counters["delegate_pass_with_legal_peng_windows"] -
                       counters["tian_ting_preserved_pass_windows"])
    else:
        raise ValueError("unexpected duel policy in telemetry")
    if peng_to_pass != expected_pp or pass_to_peng != expected_ap:
        raise ValueError("duel override counters disagree with frozen policy rule")
    return peng_to_pass + pass_to_peng


def _audit_game(game: Any, expected_policy_by_seat: Mapping[int, str]) -> None:
    if type(game) is not dict:
        raise ValueError("duel game result must be an object")
    required = set(_GAME_RESULT_KEYS) | {"agent_telemetry"}
    if set(game) != required:
        raise ValueError("duel game result fields malformed")
    if game["phase"] not in ("finished", "wall_exhausted"):
        raise ValueError("duel game is not a complete authoritative terminal game")
    arrays = {}
    for name in ("official_net_by_seat", "win_points_by_seat",
                 "kong_points_by_seat", "exhaustive_points_by_seat",
                 "win_events_by_seat"):
        values = game[name]
        if (type(values) is not list or len(values) != 4 or
                any(type(v) is not int for v in values)):
            raise ValueError("duel ledger array malformed: " + name)
        arrays[name] = values
    if (sum(arrays["official_net_by_seat"]) != 0 or
            sum(arrays["win_points_by_seat"]) != 0 or
            sum(arrays["kong_points_by_seat"]) != 0 or
            sum(arrays["exhaustive_points_by_seat"]) != 0 or
            any(arrays["official_net_by_seat"][s] !=
                arrays["win_points_by_seat"][s] +
                arrays["kong_points_by_seat"][s] +
                arrays["exhaustive_points_by_seat"][s] for s in range(4))):
        raise ValueError("duel official win/kong/exhaustive ledger does not reconcile")
    events = arrays["win_events_by_seat"]
    if any(v not in (0, 1) for v in events):
        raise ValueError("duel win event count invalid")
    kinds = game["win_kinds_by_seat"]
    if type(kinds) is not list or len(kinds) != 4:
        raise ValueError("duel win kinds array malformed")
    for seat in range(4):
        row = kinds[seat]
        if (type(row) is not dict or set(row) != set(WIN_KINDS) or
                any(type(row[k]) is not int or row[k] < 0 for k in WIN_KINDS) or
                sum(row.values()) != events[seat]):
            raise ValueError("duel win kinds disagree with win events")
    if (game["phase"] == "finished" and sum(events) != 3) or (
            game["phase"] == "wall_exhausted" and sum(events) >= 3):
        raise ValueError("duel terminal phase disagrees with winner count")
    telemetry = game["agent_telemetry"]
    if type(telemetry) is not dict or set(telemetry) != {"0", "1", "2", "3"}:
        raise ValueError("duel game telemetry must cover all four seats")
    for seat in range(4):
        _audit_telemetry(telemetry[str(seat)], expected_policy_by_seat[seat])


def _audit_case(case: Any, expected_seed: int,
                candidates: tuple[str, ...]) -> None:
    if (type(case) is not dict or
            set(case) != {
                "private_original_shuffle_seed", "complete_authoritative_games",
                "same_natural_shuffle_all_games", "declared_candidates",
                "baseline", "candidate_games", "no_online_promotion",
            } or
            type(case["private_original_shuffle_seed"]) is not int or
            case["private_original_shuffle_seed"] != expected_seed or
            case["complete_authoritative_games"] != 1 + 4 * len(candidates) or
            case["same_natural_shuffle_all_games"] is not True or
            case["declared_candidates"] != list(candidates) or
            case["no_online_promotion"] is not True):
        raise ValueError("missing or mismatched duel original-shuffle cluster")
    _audit_game(case["baseline"], {s: OBSERVER_POLICY for s in range(4)})
    games = case["candidate_games"]
    if type(games) is not dict or set(games) != set(candidates):
        raise ValueError("duel candidate game collection malformed")
    baseline = case["baseline"]
    for cid in candidates:
        rows = games[cid]
        if type(rows) is not list or len(rows) != 4:
            raise ValueError("duel candidate must contain all four rotated seats")
        for seat, row in enumerate(rows):
            if (type(row) is not dict or set(row) != {"seat", "candidate_game"} or
                    type(row["seat"]) is not int or row["seat"] != seat):
                raise ValueError("wrong or repeated duel seat rotation")
            expected = {s: (cid if s == seat else OBSERVER_POLICY) for s in range(4)}
            game = row["candidate_game"]
            _audit_game(game, expected)
            overrides = _audit_telemetry(
                game["agent_telemetry"][str(seat)], cid
            )
            if overrides == 0 and any(
                game[key] != baseline[key] for key in _GAME_RESULT_KEYS
            ):
                raise ValueError(
                    "candidate with zero overrides must exactly match baseline"
                )


def _shard_path(output: Path, index: int) -> Path:
    return output / SHARD_DIR / f"index-{index:08d}.json"


def _load_shards(output: Path, seeds: int, seed_start: int,
                 candidates: tuple[str, ...], digest: str
                 ) -> dict[int, dict[str, Any]]:
    root = output / SHARD_DIR
    if not root.exists():
        return {}
    if not root.is_dir():
        raise ValueError("duel resume shard path is not a directory")
    loaded: dict[int, dict[str, Any]] = {}
    for path in root.iterdir():
        if ".tmp-" in path.name and path.is_file():
            continue
        if (not path.is_file() or len(path.name) != 19 or
                not path.name.startswith("index-") or
                not path.name[6:14].isdigit() or
                not path.name.endswith(".json")):
            raise ValueError("unexpected file in duel resume shard folder")
        index = int(path.name[6:14])
        if not 0 <= index < seeds or index in loaded:
            raise ValueError("out-of-plan or duplicate duel shuffle shard")
        envelope = _get_json(path)
        if (set(envelope) != {
                "protocol", "index", "candidate_source_sha256",
                "sha256_case", "private_case"} or
                envelope["protocol"] != SHARD_PROTOCOL or
                type(envelope["index"]) is not int or
                envelope["index"] != index or
                envelope["candidate_source_sha256"] != digest or
                type(envelope["private_case"]) is not dict):
            raise ValueError("duel resume shard comes from another plan or source")
        case = envelope["private_case"]
        _audit_case(case, seed_start + index, candidates)
        if envelope["sha256_case"] != _paired_digest(case):
            raise ValueError("duel private shuffle shard checksum mismatch")
        loaded[index] = case
    return loaded


def _save_shard(output: Path, index: int, case: dict[str, Any],
                candidates: tuple[str, ...], digest: str) -> None:
    _audit_case(case, case["private_original_shuffle_seed"], candidates)
    _write_atomic(_shard_path(output, index), {
        "protocol": SHARD_PROTOCOL,
        "index": index,
        "candidate_source_sha256": digest,
        "sha256_case": _paired_digest(case),
        "private_case": case,
    })


def _latency_summary(samples: list[int]) -> dict[str, Any]:
    if not samples:
        return {"calls": 0}
    ordered = sorted(samples)
    return {
        "calls": len(ordered),
        "mean_ms": round(mean(ordered) / 1e6, 5),
        "p95_ms": round(_percentile(ordered, 0.95) / 1e6, 5),
        "max_ms": round(ordered[-1] / 1e6, 5),
    }


def _cluster_bootstrap_interval(values: list[float]) -> list[float]:
    rng = Random(BOOTSTRAP_RANDOM_SEED)
    n = len(values)
    draws = sorted(
        mean(values[rng.randrange(n)] for _ in range(n))
        for _ in range(BOOTSTRAP_RESAMPLES)
    )
    return [
        round(_percentile(draws, 0.025), 5),
        round(_percentile(draws, 0.975), 5),
    ]


def _aggregate(cases: list[dict[str, Any]],
               candidates: tuple[str, ...]) -> dict[str, Any]:
    count = len(cases)
    if count < 1:
        raise ValueError("duel aggregation requires completed clusters")
    for index, case in enumerate(cases):
        _audit_case(case, case["private_original_shuffle_seed"], candidates)
        if index and case["private_original_shuffle_seed"] <= cases[index - 1][
                "private_original_shuffle_seed"]:
            raise ValueError("duel cases must be in strictly increasing seed order")
    reports: dict[str, Any] = {}
    for cid in candidates:
        cluster_deltas: list[float] = []
        per_seat: list[list[int]] = [[] for _ in range(4)]
        component_cluster_means: dict[str, list[float]] = {
            name: [] for name in COMPONENTS
        }
        candidate_wins = 0
        baseline_wins = 0
        seat_games = 0
        candidate_win_kinds = {kind: 0 for kind in WIN_KINDS}
        opportunities = {name: 0 for name in REQUIRED_COUNTERS}
        latency_candidate: dict[str, list[int]] = {
            name: [] for name in LATENCY_METHODS
        }
        latency_challenge: dict[str, list[int]] = {
            name: [] for name in LATENCY_METHODS
        }
        total_overrides = 0
        overrides_by_kind = {"claim_peng_to_pass": 0, "claim_pass_to_peng": 0}
        clusters_with_override = 0
        for case in cases:
            baseline = case["baseline"]
            seat_values = []
            seat_components: dict[str, list[int]] = {name: [] for name in COMPONENTS}
            any_override = False
            for row in case["candidate_games"][cid]:
                seat = row["seat"]
                game = row["candidate_game"]
                delta = (game["official_net_by_seat"][seat] -
                         baseline["official_net_by_seat"][seat])
                deltas = {
                    name: (game[f"{name}_points_by_seat"][seat] -
                           baseline[f"{name}_points_by_seat"][seat])
                    for name in COMPONENTS
                }
                if delta != sum(deltas.values()):
                    raise RuntimeError("duel candidate delta components do not reconcile")
                seat_values.append(delta)
                per_seat[seat].append(delta)
                for name in COMPONENTS:
                    seat_components[name].append(deltas[name])
                candidate_wins += game["win_events_by_seat"][seat]
                baseline_wins += baseline["win_events_by_seat"][seat]
                seat_games += 1
                for kind in WIN_KINDS:
                    candidate_win_kinds[kind] += game["win_kinds_by_seat"][seat][kind]
                telemetry = game["agent_telemetry"][str(seat)]
                counters = telemetry["counters"]
                for name in REQUIRED_COUNTERS:
                    opportunities[name] += counters[name]
                override_n = (counters["claim_peng_to_pass_overrides"] +
                              counters["claim_pass_to_peng_overrides"])
                total_overrides += override_n
                overrides_by_kind["claim_peng_to_pass"] += counters[
                    "claim_peng_to_pass_overrides"]
                overrides_by_kind["claim_pass_to_peng"] += counters[
                    "claim_pass_to_peng_overrides"]
                any_override = any_override or override_n > 0
                for method in LATENCY_METHODS:
                    latency_candidate[method].extend(
                        telemetry["latency_ns_by_method"][method])
            for telemetry in baseline["agent_telemetry"].values():
                for method in LATENCY_METHODS:
                    latency_challenge[method].extend(
                        telemetry["latency_ns_by_method"][method])
            cluster_deltas.append(mean(seat_values))
            for name in COMPONENTS:
                component_cluster_means[name].append(mean(seat_components[name]))
            if any_override:
                clusters_with_override += 1
        report = {
            "mean_paired_official_net_delta_points": round(mean(cluster_deltas), 5),
            "mean_paired_paid_components_points": {
                name: round(mean(component_cluster_means[name]), 5)
                for name in COMPONENTS
            },
            "per_seat_mean_official_net_delta_points": [
                round(mean(values), 5) for values in per_seat
            ],
            "original_shuffles_positive_delta": sum(v > 0 for v in cluster_deltas),
            "original_shuffles_negative_delta": sum(v < 0 for v in cluster_deltas),
            "original_shuffles_zero_delta": sum(v == 0 for v in cluster_deltas),
            "original_shuffles_with_any_candidate_override": clusters_with_override,
            "total_candidate_overrides": total_overrides,
            "override_counts_by_kind": overrides_by_kind,
            "candidate_seat_games": seat_games,
            "candidate_seat_win_events": candidate_wins,
            "challenge_baseline_same_seat_win_events": baseline_wins,
            "candidate_seat_win_rate": round(candidate_wins / seat_games, 5),
            "challenge_baseline_same_seat_win_rate": round(baseline_wins / seat_games, 5),
            "win_rate_delta_candidate_minus_challenge": round(
                (candidate_wins - baseline_wins) / seat_games, 5),
            "candidate_win_kind_counts": candidate_win_kinds,
            "candidate_seat_opportunity_counters": opportunities,
            "decision_latency_ms_descriptive": {
                "candidate_policy": {
                    method: _latency_summary(latency_candidate[method])
                    for method in LATENCY_METHODS
                },
                "challenge_observed_baseline": {
                    method: _latency_summary(latency_challenge[method])
                    for method in LATENCY_METHODS
                },
            },
            "enough_independent_shuffles_for_exploratory_interval":
                count >= MIN_INDEPENDENT_SEEDS_FOR_EXPLORATORY_INTERVAL,
            "cluster_bootstrap_95_percentile_interval": (
                _cluster_bootstrap_interval(cluster_deltas)
                if count >= MIN_INDEPENDENT_SEEDS_FOR_EXPLORATORY_INTERVAL
                else None
            ),
        }
        if (abs(sum(report["mean_paired_paid_components_points"].values()) -
                report["mean_paired_official_net_delta_points"]) > 0.00005):
            raise RuntimeError("duel aggregate official payout does not reconcile")
        if (report["original_shuffles_positive_delta"] +
                report["original_shuffles_negative_delta"] +
                report["original_shuffles_zero_delta"] != count or
                report["candidate_seat_games"] != 4 * count):
            raise RuntimeError("duel aggregate cluster accounting mismatch")
        reports[cid] = report
    return {
        "protocol": PROTOCOL,
        "completed_original_shuffle_clusters": count,
        "registered_candidate_ids": list(candidates),
        "real_complete_paid_games": (1 + 4 * len(candidates)) * count,
        "challenge_baseline_games": count,
        "candidate_rotation_games": 4 * len(candidates) * count,
        "seat_rotations_per_candidate_per_shuffle": 4,
        "original_shuffle_seed_is_statistical_unit": True,
        "seat_rotations_within_shuffle_are_correlated_not_independent": True,
        "m451_no_promotion_gate_verified": True,
        "frozen_candidate_source_digest_checked": True,
        "evaluation_shuffle_seeds_disjoint_from_all_registered_history_plans": True,
        "evaluation_shuffle_seeds_disjoint_from_training_cohort": True,
        "no_candidate_promoted_or_online_challenge_changed": True,
        "no_strength_improvement_or_causal_single_action_claim": True,
        "descriptive_latency_only_depends_on_local_machine_load": True,
        "latency_measured_warm_cache_with_role_order_alternating_by_cluster_parity": True,
        "bootstrap_interval_descriptive_not_population_proof": True,
        "no_original_shuffle_seed_tiles_hands_wall_or_source_hash_in_safe_report": True,
        "candidates": reports,
    }


def run_policy_duel(
    *, seed_start: int, seeds: int, candidates: tuple[str, ...] | list[str] | str,
    out_dir: Path, gate_report: Path, history_root: Path,
    resume: bool = False,
) -> dict[str, Any]:
    if type(resume) is not bool:
        raise ValueError("resume must be a boolean")
    candidate_ids = normalize_candidates(candidates)
    gate = _private_location(Path(gate_report))
    history = _private_location(Path(history_root))
    output = _private_location(Path(out_dir))
    if output in {gate, history} or output in history.parents or output in gate.parents:
        raise ValueError("duel output must not overlap the gate report or history root")
    if not gate.is_file():
        raise ValueError("M4.51 gate report missing; run the local M4.51 audit first")
    validate_fresh_seed_plan(history, seed_start, seeds)
    if "identity_calibration_v1" in candidate_ids and seeds > 2:
        raise ValueError("identity calibration is a smoke check; use at most 2 seeds")
    gate_status = verify_m451_gate(gate)
    digest = _frozen_source_digest()
    plan = {
        "protocol": PROTOCOL,
        "shard_protocol": SHARD_PROTOCOL,
        "private_gate_report": str(gate),
        "private_history_data_directory": str(history),
        "private_seed_start": seed_start,
        "original_shuffle_clusters": seeds,
        "registered_candidate_ids": list(candidate_ids),
        "frozen_candidate_specs": [
            {"candidate_id": cid, **CANDIDATE_REGISTRY[cid]}
            for cid in candidate_ids
        ],
        "candidate_source_sha256": digest,
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "bootstrap_random_seed": BOOTSTRAP_RANDOM_SEED,
        "min_independent_seeds_for_exploratory_interval":
            MIN_INDEPENDENT_SEEDS_FOR_EXPLORATORY_INTERVAL,
        "online_promotion_allowed": False,
        "live_challenge_policy_unchanged": True,
    }
    if resume:
        if not output.is_dir() or not (output / PLAN).is_file():
            raise ValueError("resume requires an existing M4.52 private duel plan")
        if _get_json(output / PLAN) != plan:
            raise ValueError("duel resume plan, frozen source, candidates or seeds changed")
        if any(p.name not in {PLAN, SHARD_DIR, SUMMARY} and ".tmp-" not in p.name
               for p in output.iterdir()):
            raise ValueError("unexpected file in duel resume directory")
        saved = _load_shards(output, seeds, seed_start, candidate_ids, digest)
        if (output / SUMMARY).exists() and len(saved) != seeds:
            raise ValueError("final duel summary exists but complete seed shards missing")
    else:
        if output.exists() and any(output.iterdir()):
            raise ValueError("duel requires a new empty output directory")
        output.mkdir(parents=True, exist_ok=True)
        _write_atomic(output / PLAN, plan)
        saved = {}
    (output / SHARD_DIR).mkdir(exist_ok=True)
    cases = []
    for index in range(seeds):
        case = saved.get(index)
        if case is None:
            _warm_engine_caches()
            case = _one_original_shuffle(
                seed_start + index, candidate_ids, reverse=bool(index % 2)
            )
            _audit_case(case, seed_start + index, candidate_ids)
            _save_shard(output, index, case, candidate_ids, digest)
        cases.append(case)
    safe = _aggregate(cases, candidate_ids)
    safe["gate_status"] = gate_status
    safe["resumed_completed_shuffle_shards_reused"] = len(saved)
    _write_atomic(output / SUMMARY, safe)
    return safe