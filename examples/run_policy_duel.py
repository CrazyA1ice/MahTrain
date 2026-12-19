r"""M4.52: preregistered FULL-POLICY candidate vs Challenge four-seat duel.

At MahTrain root on Windows PowerShell (after the M4.51 local audit):

 python examples\run_policy_duel.py --seed-start 94000 --seeds 20 --candidates pass_peng_reference_v1,always_peng_reference_v1 --out-dir data/selfplay/m452-policy-duel-20

Smoke calibration (identity candidate must reproduce Challenge exactly):

 python examples\run_policy_duel.py --seed-start 94000 --seeds 1 --candidates identity_calibration_v1 --out-dir data/selfplay/m452-calibration-1

Resume ONLY with identical args plus --resume. Publish only the SAFE
safe_policy_duel_summary.json, never the private plan, seed shards or sources.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mahtrain_core.ai_policy_duel import (
    SUMMARY, normalize_candidates, run_policy_duel,
)


def main() -> None:
    p = argparse.ArgumentParser(
        description=(
            "M4.52 frozen complete candidate policy vs unchanged Challenge: "
            "real four-seat rotated A/B on unseen original shuffle clusters"
        ),
    )
    p.add_argument("--seed-start", type=int, required=True)
    p.add_argument("--seeds", type=int, default=20)
    p.add_argument(
        "--candidates", type=str,
        default="pass_peng_reference_v1,always_peng_reference_v1",
    )
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument(
        "--gate-report", type=Path,
        default=Path("data/selfplay/m451-pong-audit/safe_pong_evidence_gate.json"),
    )
    p.add_argument("--history-root", type=Path, default=Path("data/selfplay"))
    p.add_argument("--resume", action="store_true")
    a = p.parse_args()
    candidates = normalize_candidates(a.candidates)
    result = run_policy_duel(
        seed_start=a.seed_start,
        seeds=a.seeds,
        candidates=candidates,
        out_dir=a.out_dir,
        gate_report=a.gate_report,
        history_root=a.history_root,
        resume=a.resume,
    )
    print(json.dumps({
        "protocol": result["protocol"],
        "completed_original_shuffle_clusters":
            result["completed_original_shuffle_clusters"],
        "real_complete_paid_games": result["real_complete_paid_games"],
        "resumed_shards_reused": result["resumed_completed_shuffle_shards_reused"],
        "candidates": {
            cid: {
                "mean_paired_official_net_delta_points":
                    row["mean_paired_official_net_delta_points"],
                "mean_paired_paid_components_points":
                    row["mean_paired_paid_components_points"],
                "original_shuffles_positive_negative_zero": [
                    row["original_shuffles_positive_delta"],
                    row["original_shuffles_negative_delta"],
                    row["original_shuffles_zero_delta"],
                ],
                "total_candidate_overrides": row["total_candidate_overrides"],
                "candidate_seat_win_rate": row["candidate_seat_win_rate"],
                "challenge_baseline_same_seat_win_rate":
                    row["challenge_baseline_same_seat_win_rate"],
                "cluster_bootstrap_95_percentile_interval":
                    row["cluster_bootstrap_95_percentile_interval"],
            }
            for cid, row in result["candidates"].items()
        },
        "safe_report": str(a.out_dir / SUMMARY),
    }, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()