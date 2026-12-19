"""M4.52 tests: full-policy candidate vs Challenge four-seat duel protocol.

Fast unit tests cover the frozen actor-visible override contracts, M4.51 gate
fail-closed checks, historical-seed exclusion, tamper rejection and aggregate
reconciliation. One genuine integration class plays real authoritative games
(one untouched shuffle -> baseline + rotated seats for two reference
candidates) through the same engine as production.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from mahtrain_core.ai_policy_duel import (
    CANDIDATE_REGISTRY, HISTORY_PLANS, OBSERVER_POLICY, PLAN,
    PROTOCOL, REQUIRED_COUNTERS, SHARD_DIR, SUMMARY,
    DuelCandidateAgent, _aggregate, _audit_case, _load_shards,
    _one_original_shuffle, _shard_path, _audit_telemetry,
    _warm_engine_caches, normalize_candidates, run_policy_duel,
    validate_fresh_seed_plan, verify_m451_gate,
)
from mahtrain_core.ai_selfplay_local_batch import _get_json
from mahtrain_core.ai_pong_evidence_gate import load_safe_json
from mahtrain_core.ai_shadow_headtohead import _write_atomic


def make_gate_fixture(path: Path, **override) -> Path:
    gate = {
        "protocol": "m451_safe_pong_research_evidence_gate_v1",
        "recommendation": "HOLD_CURRENT_CHALLENGE_POLICY_NO_PROMOTION",
        "formal_candidate_full_game_ab_evaluation_provided": False,
        "next_research_method":
            "PREDECLARE_FULL_GAME_POLICY_VS_POLICY_HEAD_TO_HEAD_WITH_UNSEEN_SHUFFLE_CLUSTERS",
        "m449_midwall_claim_not_independently_supported": True,
    }
    gate.update(override)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(path, gate)
    return path


def make_history_root(root: Path) -> Path:
    """Minimal registered private plans with real field names in temp dir."""
    starts = {
        "m434-smoke": ("nested", 89800, 2, 2),
        "m437-shadow-2": ("field", 91100, 2, 0),
        "m439-actor-2": ("field", 91300, 2, 0),
        "m441-guarded-2": ("field", 91500, 2, 0),
        "m442-safe-ties-2": ("field", 91700, 2, 0),
        "m443-safe-tie-2": ("field", 91900, 2, 0),
        "m444-call-frontier-2": ("field", 92100, 2, 0),
        "m445-pong-2": ("field", 92300, 2, 0),
        "m446-pong-20": ("field", 92500, 20, 0),
        "m447-pong-pass-8": ("field", 92800, 8, 0),
        "m448-pong-pass-24": ("field", 93000, 24, 0),
        "m449-pong-strata-24": ("field", 93300, 24, 0),
        "m450-phase-48": ("field", 93600, 48, 0),
    }
    for folder, filename, protocol, extractor, _, _ in HISTORY_PLANS:
        kind, start, count, extra = starts[folder]
        target = root / folder / filename
        if kind == "nested":
            plan = {
                "private_reproduction_plan": {
                    "protocol": protocol, "seed_start": start,
                    "train_seeds": count, "holdout_seeds": extra,
                },
                "version": 1,
            }
        else:
            _, start_key, count_key = extractor.split(":")
            plan = {"protocol": protocol, start_key: start, count_key: count}
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(target, plan)
    return root


class FakeDelegate:
    def __init__(self, response_choice="pass", kong_choice=None):
        self.response_choice = response_choice
        self.kong_choice = kong_choice

    def exchange(self, view):
        return ["1m", "2m", "3m"]

    def missing(self, view):
        return "m"

    def response(self, view, *, rob=False):
        return self.response_choice

    def kong(self, view):
        return self.kong_choice

    def discard(self, view):
        return "1m"


def _claim_view(*, options=("pass", "peng"), tian=False, kong=None, rob=False):
    view = {
        "claim_options": list(options),
        "rob_options": ["pass", "hu"] if rob else [],
        "tian_ting": {"eligible": tian},
        "kong_options": list(kong or []),
    }
    return view


class M452CandidateContractTests(unittest.TestCase):
    def _agent(self, policy, delegate):
        agent = DuelCandidateAgent(policy, seed=94000, seat=1)
        agent._delegate = delegate
        return agent

    def test_pass_peng_reference_overrides_only_delegate_peng_to_pass(self):
        delegate = FakeDelegate("peng")
        agent = self._agent("pass_peng_reference_v1", delegate)
        view = _claim_view()
        self.assertEqual(agent.response(view), "pass")
        c = agent.telemetry()["counters"]
        self.assertEqual(c["response_calls"], 1)
        self.assertEqual(c["legal_peng_windows"], 1)
        self.assertEqual(c["delegate_peng_windows"], 1)
        self.assertEqual(c["claim_peng_to_pass_overrides"], 1)
        self.assertEqual(c["claim_pass_to_peng_overrides"], 0)
        delegate.response_choice = "pass"
        self.assertEqual(agent.response(view), "pass")
        delegate.response_choice = "ming_gang"
        self.assertEqual(agent.response(_claim_view(options=("pass", "peng", "ming_gang"))),
                         "ming_gang")
        delegate.response_choice = "hu"
        self.assertEqual(agent.response(_claim_view(options=("pass", "hu", "peng"))), "hu")
        delegate.response_choice = "hu"
        self.assertEqual(agent.response(_claim_view(options=("pass", "hu"), rob=True),
                                        rob=True), "hu")
        self.assertEqual(agent.telemetry()["counters"]["rob_windows"], 1)

    def test_always_peng_reference_keeps_tian_ting_and_non_pass_decisions(self):
        delegate = FakeDelegate("pass")
        agent = self._agent("always_peng_reference_v1", delegate)
        self.assertEqual(agent.response(_claim_view()), "peng")
        c = agent.telemetry()["counters"]
        self.assertEqual(c["delegate_pass_with_legal_peng_windows"], 1)
        self.assertEqual(c["tian_ting_preserved_pass_windows"], 0)
        self.assertEqual(c["claim_pass_to_peng_overrides"], 1)
        # Verified Tian Ting eligibility keeps Challenge's pass.
        self.assertEqual(agent.response(_claim_view(tian=True)), "pass")
        c = agent.telemetry()["counters"]
        self.assertEqual(c["delegate_pass_with_legal_peng_windows"], 2)
        self.assertEqual(c["tian_ting_preserved_pass_windows"], 1)
        self.assertEqual(c["claim_pass_to_peng_overrides"], 1)
        # No peng option -> never override pass.
        self.assertEqual(agent.response(_claim_view(options=("pass",))), "pass")
        # Rob-kong window is never touched even if peng appears in garbage view.
        self.assertEqual(agent.response(_claim_view(options=("pass", "peng"), rob=True),
                                        rob=True), "pass")
        # Challenge's own peng/ming_gang/hu decisions stay exactly the delegate.
        for choice in ("peng", "ming_gang", "hu"):
            delegate.response_choice = choice
            options = ("pass", "peng", "ming_gang", "hu")
            self.assertEqual(agent.response(_claim_view(options=options)), choice)
        _audit_telemetry(agent.telemetry(), "always_peng_reference_v1")

    def test_identity_and_observer_never_change_any_decision(self):
        for policy in ("identity_calibration_v1", OBSERVER_POLICY):
            delegate = FakeDelegate("peng")
            agent = self._agent(policy, delegate)
            self.assertEqual(agent.response(_claim_view()), "peng")
            c = agent.telemetry()["counters"]
            self.assertEqual(c["claim_peng_to_pass_overrides"], 0)
            self.assertEqual(c["claim_pass_to_peng_overrides"], 0)
            self.assertEqual(c["delegate_peng_windows"], 1)
            _audit_telemetry(agent.telemetry(), policy)

    def test_complete_policy_surfaces_delegate_and_record_telemetry(self):
        delegate = FakeDelegate("pass", kong_choice={"type": "an_gang", "tile": "1m"})
        agent = self._agent("pass_peng_reference_v1", delegate)
        self.assertEqual(agent.exchange({}), ["1m", "2m", "3m"])
        self.assertEqual(agent.missing({}), "m")
        self.assertEqual(agent.kong({"kong_options": [{"type": "an_gang", "tile": "1m"}]}),
                         {"type": "an_gang", "tile": "1m"})
        self.assertEqual(agent.discard({}), "1m")
        telemetry = agent.telemetry()
        c = telemetry["counters"]
        self.assertEqual((c["exchange_calls"], c["missing_calls"], c["kong_calls"],
                          c["kong_option_windows"], c["discard_calls"]),
                         (1, 1, 1, 1, 1))
        for method, key in (("exchange", "exchange_calls"),
                            ("missing", "missing_calls"), ("kong", "kong_calls"),
                            ("discard", "discard_calls")):
            self.assertEqual(len(telemetry["latency_ns_by_method"][method]), c[key])
        self.assertEqual(set(c), set(REQUIRED_COUNTERS))
        text = json.dumps(telemetry)
        for forbidden in ("hand", "wall", "opponent", "seed"):
            self.assertNotIn(forbidden, text.lower())

    def test_illegal_delegate_or_override_choice_fails_closed(self):
        delegate = FakeDelegate("peng")
        agent = self._agent("pass_peng_reference_v1", delegate)
        with self.assertRaises(RuntimeError):
            agent.response(_claim_view(options=("pass",)))  # peng not legal here
        delegate = FakeDelegate("peng")
        agent = self._agent("pass_peng_reference_v1", delegate)
        # Never fabricates an option that is absent from the own-view options.
        view = _claim_view()
        view["claim_options"] = ["peng"]
        with self.assertRaises(RuntimeError):
            agent.response(view)  # pass would be illegal because not offered

    def test_registry_is_frozen_reference_only_and_normalization_is_strict(self):
        self.assertEqual(set(CANDIDATE_REGISTRY), {
            "identity_calibration_v1", "pass_peng_reference_v1", "always_peng_reference_v1",
        })
        for spec in CANDIDATE_REGISTRY.values():
            self.assertTrue(spec["uses_only_actor_own_view"])
            self.assertFalse(spec["fitted_on_evaluation_outcomes"])
            self.assertFalse(spec["strength_improvement_claimed"])
            self.assertFalse(spec["online_promotion_allowed"])
        self.assertEqual(CANDIDATE_REGISTRY["identity_calibration_v1"]
                         ["declared_changed_action_surfaces"], [])
        self.assertEqual(CANDIDATE_REGISTRY["pass_peng_reference_v1"]
                         ["declared_changed_action_surfaces"], ["claim_peng_to_pass"])
        self.assertEqual(CANDIDATE_REGISTRY["always_peng_reference_v1"]
                         ["declared_changed_action_surfaces"], ["claim_pass_to_peng"])
        self.assertEqual(normalize_candidates("pass_peng_reference_v1,always_peng_reference_v1"),
                         ("pass_peng_reference_v1", "always_peng_reference_v1"))
        for bad in ("", "unknown", "pass_peng_reference_v1,pass_peng_reference_v1",
                    "pass_peng_reference_v1,always_peng_reference_v1,identity_calibration_v1",
                    "identity_calibration_v1,pass_peng_reference_v1"):
            with self.assertRaises(ValueError):
                normalize_candidates(bad)


class M452GateAndProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.gate = make_gate_fixture(self.root / "gate.json")
        self.history = make_history_root(self.root / "history")

    def tearDown(self):
        self.tmp.cleanup()

    def test_authentic_gate_fixture_verifies_and_tampering_fails_closed(self):
        self.assertEqual(verify_m451_gate(self.gate), {
            "gate_protocol_verified": True,
            "gate_recommendation": "HOLD_CURRENT_CHALLENGE_POLICY_NO_PROMOTION",
        })
        for override in (
            {"protocol": "something_else"},
            {"recommendation": "PROMOTE"},
            {"formal_candidate_full_game_ab_evaluation_provided": True},
            {"next_research_method": "SOMETHING_ELSE"},
            {"m449_midwall_claim_not_independently_supported": False},
        ):
            bad = make_gate_fixture(self.root / "bad-gate.json", **override)
            with self.assertRaises(ValueError):
                verify_m451_gate(bad)

    def test_real_m451_local_gate_report_if_present(self):
        real = ROOT / "data" / "selfplay" / "m451-pong-audit" / "safe_pong_evidence_gate.json"
        if real.is_file():
            status = verify_m451_gate(real)
            self.assertTrue(status["gate_protocol_verified"])

    def test_fresh_seed_range_must_be_disjoint_from_every_registered_plan(self):
        validate_fresh_seed_plan(self.history, 94000, 20)
        for taken in (89800, 89803, 92807, 93023, 93323, 93647, 93600):
            with self.assertRaises(ValueError):
                validate_fresh_seed_plan(self.history, taken, 1)
        # Explicit boundary: history ends at 93647, so 94000..94019 is free.
        validate_fresh_seed_plan(self.history, 94000, 20)
        for bad_start, bad_count in ((-1, 1), (94000, 0), (94000, 101)):
            with self.assertRaises(ValueError):
                validate_fresh_seed_plan(self.history, bad_start, bad_count)

    def test_missing_or_wrong_historical_plan_fails_closed(self):
        import shutil
        shutil.rmtree(self.history / "m450-phase-48")
        with self.assertRaises(ValueError):
            validate_fresh_seed_plan(self.history, 94000, 20)
        wrong = self.history / "m447-pong-pass-8" / "PRIVATE_m447_pass_peng_branch_plan.json"
        wrong.write_text(json.dumps({"protocol": "wrong", "private_natural_shuffle_start": 92800,
                                     "private_independent_shuffle_count": 8}), encoding="utf8")
        with self.assertRaises(ValueError):
            validate_fresh_seed_plan(self.history, 94000, 20)


class M452AuditAndAggregateLogicTests(unittest.TestCase):
    """Synthetic in-memory cases for tamper / reconciliation logic only."""

    @staticmethod
    def _game(policy_by_seat, nets, components, events, kinds, overrides_counters):
        telemetry = {}
        for seat in range(4):
            policy = policy_by_seat[seat]
            counters = {name: 0 for name in REQUIRED_COUNTERS}
            counters["exchange_calls"] = 1
            counters["missing_calls"] = 1
            counters["discard_calls"] = 2
            counters["kong_calls"] = 1
            counters.update(overrides_counters.get(seat, {}))
            latency = {}
            for method, key in (("exchange", "exchange_calls"), ("missing", "missing_calls"),
                                ("kong", "kong_calls"), ("discard", "discard_calls"),
                                ("response", "response_calls")):
                latency[method] = [1000] * counters[key]
            telemetry[str(seat)] = {"policy_id": policy, "counters": counters,
                                    "latency_ns_by_method": latency}
        return {
            "phase": "wall_exhausted",
            "official_net_by_seat": list(nets),
            "win_points_by_seat": list(components["win"]),
            "kong_points_by_seat": list(components["kong"]),
            "exhaustive_points_by_seat": list(components["exhaustive"]),
            "win_events_by_seat": list(events),
            "win_kinds_by_seat": kinds,
            "agent_telemetry": telemetry,
        }

    def _case(self, seed=94000, candidates=("pass_peng_reference_v1",),
              baseline_nets=(30, -10, -10, -10), cand_nets=(40, -10, -10, -20),
              override_peng=1, apply_cand=True):
        zeros = [0, 0, 0, 0]

        def kinds_for(events):
            return [{"ron": events[s], "self_draw": 0, "rob_kong": 0} for s in range(4)]

        base_events = [1, 0, 0, 0]
        base = self._game(
            {s: OBSERVER_POLICY for s in range(4)}, baseline_nets,
            {"win": baseline_nets, "kong": zeros, "exhaustive": zeros},
            base_events, kinds_for(base_events), {},
        )
        rows = []
        for seat in range(4):
            nets = list(baseline_nets)
            events = list(base_events)
            if seat == 0 and apply_cand:
                nets = list(cand_nets)
                events = [1, 0, 0, 0] if cand_nets[0] else [0, 0, 0, 0]
            extra = {seat: {"response_calls": override_peng,
                            "legal_peng_windows": override_peng,
                            "delegate_peng_windows": override_peng,
                            "claim_peng_to_pass_overrides": override_peng}} if seat == 0 else {}
            policy = {s: (candidates[0] if s == seat else OBSERVER_POLICY) for s in range(4)}
            game = self._game(policy, nets,
                              {"win": nets, "kong": zeros, "exhaustive": zeros},
                              events, kinds_for(events), extra)
            rows.append({"seat": seat, "candidate_game": game})
        return {
            "private_original_shuffle_seed": seed,
            "complete_authoritative_games": 1 + 4 * len(candidates),
            "same_natural_shuffle_all_games": True,
            "declared_candidates": list(candidates),
            "baseline": base,
            "candidate_games": {candidates[0]: rows},
            "no_online_promotion": True,
        }

    def test_valid_synthetic_case_audits_and_aggregates(self):
        case = self._case()
        _audit_case(case, 94000, ("pass_peng_reference_v1",))
        report = _aggregate([case], ("pass_peng_reference_v1",))
        row = report["candidates"]["pass_peng_reference_v1"]
        self.assertEqual(row["mean_paired_official_net_delta_points"], 2.5)  # (10+0+0+0)/4
        self.assertEqual(row["mean_paired_paid_components_points"],
                         {"win": 2.5, "kong": 0.0, "exhaustive": 0.0})
        self.assertEqual(row["total_candidate_overrides"], 1)
        self.assertEqual(row["original_shuffles_positive_delta"], 1)
        self.assertIsNone(row["cluster_bootstrap_95_percentile_interval"])
        self.assertFalse(row["enough_independent_shuffles_for_exploratory_interval"])
        self.assertEqual(row["candidate_seat_win_rate"], 0.25)
        self.assertEqual(row["challenge_baseline_same_seat_win_rate"], 0.25)

    def test_zero_override_candidate_must_exactly_equal_baseline(self):
        case = self._case(override_peng=0, apply_cand=True)
        with self.assertRaises(ValueError):
            _audit_case(case, 94000, ("pass_peng_reference_v1",))
        case = self._case(override_peng=0, apply_cand=False)
        _audit_case(case, 94000, ("pass_peng_reference_v1",))

    def test_ledger_and_override_inconsistencies_fail_closed(self):
        case = self._case()
        bad = deepcopy(case)
        bad["baseline"]["kong_points_by_seat"] = [0, 0, 0, 10]
        with self.assertRaises(ValueError):
            _audit_case(bad, 94000, ("pass_peng_reference_v1",))
        bad = deepcopy(case)
        bad["candidate_games"]["pass_peng_reference_v1"][0]["candidate_game"][
            "agent_telemetry"]["0"]["counters"]["claim_peng_to_pass_overrides"] = 0
        with self.assertRaises(ValueError):
            _audit_case(bad, 94000, ("pass_peng_reference_v1",))
        bad = deepcopy(case)
        bad["candidate_games"]["pass_peng_reference_v1"][1]["seat"] = 0
        with self.assertRaises(ValueError):
            _audit_case(bad, 94000, ("pass_peng_reference_v1",))

    def test_cluster_bootstrap_interval_appears_at_twenty_independent_shuffles(self):
        cases = [self._case(seed=94000 + i) for i in range(20)]
        report = _aggregate(cases, ("pass_peng_reference_v1",))
        row = report["candidates"]["pass_peng_reference_v1"]
        self.assertTrue(row["enough_independent_shuffles_for_exploratory_interval"])
        low, high = row["cluster_bootstrap_95_percentile_interval"]
        self.assertLessEqual(low, row["mean_paired_official_net_delta_points"])
        self.assertGreaterEqual(high, row["mean_paired_official_net_delta_points"])
        self.assertEqual(report["real_complete_paid_games"], 100)


class M452RealDuelIntegrationTests(unittest.TestCase):
    """Genuine authoritative games, one untouched shuffle, two candidates."""

    candidates = ("pass_peng_reference_v1", "always_peng_reference_v1")
    seed_start = 94000

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.gate = make_gate_fixture(cls.root / "gate.json")
        cls.history = make_history_root(cls.root / "history")
        cls.output = cls.root / "duel"
        cls.result = run_policy_duel(
            seed_start=cls.seed_start, seeds=1, candidates=cls.candidates,
            out_dir=cls.output, gate_report=cls.gate, history_root=cls.history,
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_nine_real_games_one_cluster_and_reconciled_safe_summary(self):
        r = self.result
        self.assertEqual(r["protocol"], PROTOCOL)
        self.assertEqual(r["completed_original_shuffle_clusters"], 1)
        self.assertEqual(r["real_complete_paid_games"], 9)
        self.assertEqual(r["challenge_baseline_games"], 1)
        self.assertEqual(r["candidate_rotation_games"], 8)
        self.assertTrue(r["m451_no_promotion_gate_verified"])
        self.assertTrue(r["no_candidate_promoted_or_online_challenge_changed"])
        self.assertEqual(r, _get_json(self.output / SUMMARY))
        for cid in self.candidates:
            row = r["candidates"][cid]
            self.assertEqual(row["candidate_seat_games"], 4)
            self.assertAlmostEqual(
                sum(row["mean_paired_paid_components_points"].values()),
                row["mean_paired_official_net_delta_points"], delta=0.00005,
            )
            self.assertEqual(
                row["original_shuffles_positive_delta"] +
                row["original_shuffles_negative_delta"] +
                row["original_shuffles_zero_delta"], 1)
            self.assertIsNone(row["cluster_bootstrap_95_percentile_interval"])
            self.assertFalse(row["enough_independent_shuffles_for_exploratory_interval"])
            counters = row["candidate_seat_opportunity_counters"]
            if cid == "pass_peng_reference_v1":
                self.assertEqual(row["total_candidate_overrides"],
                                 counters["delegate_peng_windows"])
            else:
                self.assertEqual(
                    row["total_candidate_overrides"],
                    counters["delegate_pass_with_legal_peng_windows"] -
                    counters["tian_ting_preserved_pass_windows"])
            for role in ("candidate_policy", "challenge_observed_baseline"):
                lat = row["decision_latency_ms_descriptive"][role]
                self.assertGreater(lat["discard"]["calls"], 0)
                self.assertGreater(lat["response"]["calls"], 0)
                self.assertEqual(lat["exchange"]["calls"], 4)
                self.assertEqual(lat["missing"]["calls"], 4)
        safe_text = (self.output / SUMMARY).read_text(encoding="utf8")
        for forbidden in (str(self.seed_start), "PRIVATE_", '"hand":', "future_wall",
                          "candidate_source_sha256", "94000"):
            self.assertNotIn(forbidden, safe_text)
        self.assertEqual(load_safe_json(self.output / SUMMARY)["protocol"], PROTOCOL)

    def test_private_shard_exists_and_tamper_is_rejected_on_resume(self):
        shard = _shard_path(self.output, 0)
        self.assertTrue(shard.is_file())
        self.assertTrue((self.output / PLAN).is_file())
        self.assertTrue((self.output / SHARD_DIR).is_dir())
        envelope = _get_json(shard)
        self.assertEqual(envelope["protocol"], "m452_full_policy_duel_original_shuffle_cluster_v1")
        with patch("mahtrain_core.ai_policy_duel._frozen_source_digest",
                   return_value=envelope["candidate_source_sha256"]):
            loaded = _load_shards(self.output, 1, self.seed_start, self.candidates,
                                  envelope["candidate_source_sha256"])
            self.assertEqual(set(loaded), {0})
        tampered = deepcopy(envelope)
        tampered["sha256_case"] = "0" * 64
        _write_atomic(shard, tampered)
        try:
            with self.assertRaises(ValueError):
                _load_shards(self.output, 1, self.seed_start, self.candidates,
                             envelope["candidate_source_sha256"])
        finally:
            _write_atomic(shard, envelope)

    def test_resume_reuses_complete_shard_without_replaying_any_game(self):
        shard = _shard_path(self.output, 0)
        original = _get_json(shard)
        _write_atomic(shard, original)
        with patch("mahtrain_core.ai_policy_duel._one_original_shuffle",
                   side_effect=AssertionError("must not replay a completed real cluster")):
            resumed = run_policy_duel(
                seed_start=self.seed_start, seeds=1, candidates=self.candidates,
                out_dir=self.output, gate_report=self.gate,
                history_root=self.history, resume=True,
            )
        self.assertEqual(resumed["resumed_completed_shuffle_shards_reused"], 1)
        baseline = {k: v for k, v in resumed.items()
                    if k != "resumed_completed_shuffle_shards_reused"}
        first = {k: v for k, v in self.result.items()
                 if k != "resumed_completed_shuffle_shards_reused"}
        self.assertEqual(baseline, first)

    def test_resume_rejects_changed_plan_or_nonempty_fresh_output(self):
        with self.assertRaises(ValueError):
            run_policy_duel(
                seed_start=self.seed_start, seeds=1,
                candidates=("pass_peng_reference_v1",),
                out_dir=self.output, gate_report=self.gate,
                history_root=self.history, resume=True,
            )
        with self.assertRaises(ValueError):
            run_policy_duel(
                seed_start=self.seed_start, seeds=1, candidates=self.candidates,
                out_dir=self.output, gate_report=self.gate,
                history_root=self.history, resume=False,
            )


class M452IdentityCalibrationIntegrationTests(unittest.TestCase):
    """Identity candidate must reproduce Challenge exactly in real games."""

    def test_identity_calibration_zero_delta_zero_override_real_games(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gate = make_gate_fixture(root / "gate.json")
            history = make_history_root(root / "history")
            out = root / "calibration"
            result = run_policy_duel(
                seed_start=94010, seeds=1, candidates="identity_calibration_v1",
                out_dir=out, gate_report=gate, history_root=history,
            )
            self.assertEqual(result["real_complete_paid_games"], 5)
            row = result["candidates"]["identity_calibration_v1"]
            self.assertEqual(row["total_candidate_overrides"], 0)
            self.assertEqual(row["mean_paired_official_net_delta_points"], 0)
            self.assertEqual(row["mean_paired_paid_components_points"],
                             {"win": 0.0, "kong": 0.0, "exhaustive": 0.0})
            self.assertEqual(row["per_seat_mean_official_net_delta_points"],
                             [0, 0, 0, 0])
            self.assertEqual(row["original_shuffles_zero_delta"], 1)
            self.assertEqual(row["win_rate_delta_candidate_minus_challenge"], 0.0)
            with self.assertRaises(ValueError):
                run_policy_duel(
                    seed_start=94010, seeds=3, candidates="identity_calibration_v1",
                    out_dir=root / "too-many", gate_report=gate, history_root=history,
                )


if __name__ == "__main__":
    unittest.main()