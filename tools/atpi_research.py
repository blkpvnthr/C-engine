#!/usr/bin/env python3
"""ATPI research runner (M9.3–M9.9) — genuine training/backtest/OOS on the local SIP corpus.

Staged, reproducible. Each stage reads genuine bronze bars and writes evidence under reports/atpi/.
Cache (large tensors) lives OUTSIDE the repo. The data-role firewall is enforced by WHICH rows a
stage reads:
  * fit        : fit-eligible symbols (consumed + fresh dev/val/calib), split==TRAIN
  * select     : fit-eligible symbols, split==DEVELOPMENT_VALIDATION
  * chrono-OOS : fit-eligible symbols, split==INDEPENDENT_HOLDOUT        (time-OOS, same symbols)
  * cross-OOS  : instrument_generalization symbols                        (symbol-OOS)
  * Gate G     : sealed_independent_certification symbols, split==INDEPENDENT_HOLDOUT (symbol+time OOS; read once)

Usage:
    python tools/atpi_research.py build      [--timeframe 5Min --horizon 12 --window 20 --stride 48]
    python tools/atpi_research.py baselines
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "atpi"
OUT.mkdir(parents=True, exist_ok=True)
CACHE = Path(os.environ.get(
    "ATPI_CACHE",
    "/private/tmp/claude-501/-Users-blkpvnthr-C-engine/df508c71-f567-4f5e-8ac7-63fcf4b67cea/scratchpad/atpi_cache"))
CACHE.mkdir(parents=True, exist_ok=True)

FIT_ROLES = {"development", "validation", "calibration", "consumed"}
GEN_ROLE = "instrument_generalization"
SEALED_ROLE = "sealed_independent_certification"


# ---------------------------------------------------------------------------------------------
def cmd_build(args) -> int:
    from cengine.lakehouse.temporal_datasets import (
        available_symbols, build_atpi_dataset, persist_gold)
    syms = list(available_symbols(args.timeframe))
    print(f"building: {len(syms)} symbols @ {args.timeframe}, horizon={args.horizon} "
          f"window={args.window} stride={args.stride}")
    t0 = time.time()
    d = build_atpi_dataset(syms, args.timeframe, horizon_bars=args.horizon, window=args.window,
                           decision_stride=args.stride, favorable_barrier=args.fav,
                           adverse_barrier=args.adv, protective_stop=0.005)
    n = len(d.get("decision_ts", []))
    if n == 0:
        print("no rows built (corpus absent?)"); return 1
    # persist flat gold + manifest
    dataset_id = f"atpi_{args.timeframe}_h{args.horizon}_w{args.window}_s{args.stride}"
    man = persist_gold(d, dataset_id)
    # cache tensors outside the repo (float32 sequences)
    np.savez(CACHE / f"{dataset_id}.npz",
             X_feat=d["X_feat"].astype(np.float32),
             X_seq=d["X_seq"].astype(np.float32),
             symbol=d["symbol"].astype(str), split=d["split"].astype(str), role=d["role"].astype(str),
             decision_idx=d["decision_idx"], decision_ts=d["decision_ts"],
             y_fwd_return_net=d["y_fwd_return_net"], y_fwd_return_gross=d["y_fwd_return_gross"],
             y_mae=d["y_mae"], y_mfe=d["y_mfe"], y_fav_first=d["y_fav_first"],
             y_barrier_code=d["y_barrier_code"], y_stop_hit=d["y_stop_hit"],
             y_resolved_net=d["y_resolved_net"], session_crossed=d["session_crossed"],
             feature_names=np.array(d["feature_names"], dtype=str))
    # split/role census
    import collections
    split_ct = collections.Counter(d["split"].tolist())
    role_ct = collections.Counter(d["role"].tolist())
    summary = {
        "dataset_id": dataset_id, "rows": int(n), "symbols": len(syms),
        "timeframe": args.timeframe, "horizon_bars": args.horizon, "window": args.window,
        "stride": args.stride, "favorable_barrier": args.fav, "adverse_barrier": args.adv,
        "split_counts": dict(split_ct), "role_counts": dict(role_ct),
        "fav_first_base_rate": float(np.mean(d["y_fav_first"])),
        "stop_hit_rate": float(np.mean(d["y_stop_hit"])),
        "mean_mae": float(np.mean(d["y_mae"])), "mean_mfe": float(np.mean(d["y_mfe"])),
        "mean_fwd_return_net": float(np.mean(d["y_fwd_return_net"])),
        "manifest_checksum": man["checksum"], "build_seconds": round(time.time() - t0, 1),
        "cache": str(CACHE / f"{dataset_id}.npz"),
    }
    (OUT / "dataset_build_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps(summary, indent=2, default=str))
    return 0


def _latest_cache() -> Path:
    caches = sorted(CACHE.glob("atpi_*.npz"), key=lambda p: p.stat().st_mtime)
    if not caches:
        raise SystemExit("no cached dataset; run `build` first")
    return caches[-1]


def _load_cache(path: Path) -> dict:
    # Cache is self-produced in this run's scratchpad (trusted); strings are stored as fixed-width
    # Unicode arrays, so allow_pickle stays False (no arbitrary-code-execution surface).
    z = np.load(path, allow_pickle=False)
    return {k: z[k] for k in z.files}


# ---------------------------------------------------------------------------------------------
def _auc(y, p) -> float:
    from sklearn.metrics import roc_auc_score
    y = np.asarray(y); p = np.asarray(p)
    if len(np.unique(y)) < 2:
        return float("nan")
    return float(roc_auc_score(y, p))


def cmd_baselines(args) -> int:
    from cengine.learning.supervised.base import (
        Standardizer, classification_metrics, regression_metrics)
    path = _latest_cache()
    d = _load_cache(path)
    role = d["role"].astype(str); split = d["split"].astype(str)
    fit_mask = np.isin(role, list(FIT_ROLES))
    tr = fit_mask & (split == "TRAIN")
    dv = fit_mask & (split == "DEVELOPMENT_VALIDATION")
    Xtr, Xdv = d["X_feat"][tr].astype(np.float64), d["X_feat"][dv].astype(np.float64)
    yfav_tr, yfav_dv = d["y_fav_first"][tr], d["y_fav_first"][dv]
    yret_tr, yret_dv = d["y_fwd_return_net"][tr], d["y_fwd_return_net"][dv]
    print(f"baselines: TRAIN={tr.sum():,} DEV={dv.sum():,}  (cache {path.name})")

    scaler = Standardizer().fit(Xtr)
    Ztr, Zdv = scaler.transform(Xtr), scaler.transform(Xdv)
    results = {"dataset": path.name, "n_train": int(tr.sum()), "n_dev": int(dv.sum()),
               "fav_first_base_rate_dev": float(np.mean(yfav_dv)),
               "classifiers": {}, "regressors": {}}

    # --- barrier classification (favorable-before-adverse) --------------------------------------
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression

    def eval_clf(name, model, X_eval, y_eval, prob):
        m = classification_metrics(y_eval, prob)
        m["auc"] = _auc(y_eval, prob)
        # rank-IC of predicted prob vs realized forward net return (does higher prob => higher return?)
        from cengine.learning.supervised.base import _rank_corr
        m["rank_ic_vs_return"] = _rank_corr(yret_dv, prob)
        results["classifiers"][name] = m
        print(f"  clf {name:16} brier={m['brier']:.4f} logloss={m['log_loss']:.4f} "
              f"auc={m['auc']:.4f} ic(ret)={m['rank_ic_vs_return']:+.4f}")

    # unconditional base-rate "model"
    base = np.full(len(yfav_dv), float(np.mean(yfav_tr)))
    eval_clf("base_rate", None, Zdv, yfav_dv, base)

    lr = LogisticRegression(max_iter=1000, C=1.0).fit(Ztr, yfav_tr)
    eval_clf("logistic", lr, Zdv, yfav_dv, lr.predict_proba(Zdv)[:, 1])

    gb = HistGradientBoostingClassifier(max_depth=4, max_iter=200, learning_rate=0.05,
                                        l2_regularization=1.0).fit(Ztr, yfav_tr)
    eval_clf("hist_gbm", gb, Zdv, yfav_dv, gb.predict_proba(Zdv)[:, 1])

    # --- forward-return regression --------------------------------------------------------------
    from sklearn.linear_model import Ridge

    def eval_reg(name, pred):
        m = regression_metrics(yret_dv, pred)
        results["regressors"][name] = m
        print(f"  reg {name:16} rmse={m['rmse']:.5f} r2={m['r2']:+.4f} "
              f"dir_acc={m['directional_accuracy']:.4f} rank_ic={m['rank_ic']:+.4f}")

    eval_reg("mean_train", np.full(len(yret_dv), float(np.mean(yret_tr))))
    rid = Ridge(alpha=10.0).fit(Ztr, yret_tr)
    eval_reg("ridge", rid.predict(Zdv))
    from sklearn.ensemble import HistGradientBoostingRegressor
    gbr = HistGradientBoostingRegressor(max_depth=4, max_iter=200, learning_rate=0.05,
                                        l2_regularization=1.0).fit(Ztr, yret_tr)
    eval_reg("hist_gbm", gbr.predict(Zdv))

    results["interpretation"] = (
        "Baselines are the honest bar ATPI must beat. AUC~0.5, rank_ic~0 and r2<=0 => no predictive "
        "edge beyond the base rate (consistent with the preserved M8 negative finding until shown "
        "otherwise on OOS).")
    (OUT / "statistical_baselines.json").write_text(json.dumps(results, indent=2, default=str))
    print("wrote reports/atpi/statistical_baselines.json")
    return 0


def _software_versions() -> dict:
    import sklearn
    v = {"numpy": np.__version__, "sklearn": sklearn.__version__}
    try:
        import mlx
        v["mlx"] = getattr(mlx, "__version__", "present")
    except Exception:  # noqa: BLE001
        pass
    return v


def _register_model(store, registry, card_cls, maturity, *, model_id, model_type, arch, framework,
                    weights, hyperparams, val_metrics, dataset_id, dataset_checksum, seed):
    from cengine.alpha.temporal.path_outcomes import PATH_OUTCOMES_VERSION
    from cengine.alpha.temporal.sequences import ATPI_FEATURE_VERSION
    version = f"{dataset_id}-{int(time.time())}"
    ref = store.save_npz(model_id, version, weights, framework=framework, name="weights")
    assert store.verify(ref), "artifact verification failed"   # reload + checksum check
    card = card_cls(
        model_id=model_id, model_version=version, model_type=model_type,
        model_architecture=arch, framework=framework, framework_version=_software_versions().get(framework, ""),
        training_device="gpu" if framework == "mlx" else "cpu",
        dataset_version=dataset_id, dataset_checksum=dataset_checksum,
        feature_schema_version=ATPI_FEATURE_VERSION, label_definition_version=PATH_OUTCOMES_VERSION,
        training_period="2020-01-01..2024-06-30", validation_period="2024-07-01..2025-06-30",
        out_of_sample_period="2026-01-01..2026-11-27 (chrono holdout; sealed cohort reserved)",
        hyperparameters=hyperparams, random_seed=seed, software_versions=_software_versions(),
        validation_metrics=val_metrics, execution_environment="research-shadow",
        artifacts={"weights": ref.to_dict()}, maturity=maturity)
    registry.register(card)
    return {"model_id": model_id, "model_version": version, "maturity": maturity,
            "artifact": ref.path, "checksum": ref.checksum, "val_metrics": val_metrics}


def cmd_train(args) -> int:
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    from cengine.learning.registry.artifacts import ArtifactStore
    from cengine.learning.registry.maturity import ModelMaturity
    from cengine.learning.registry.model_registry import LearningModelRegistry, ModelCard
    from cengine.learning.representation.temporal_autoencoder import TemporalAutoencoder
    from cengine.learning.supervised.base import (TrainConfig, classification_metrics,
                                                  regression_metrics, _rank_corr)
    from cengine.learning.supervised.mlx_models import MLXBinaryClassifier, MLXQuantileRegressor

    path = _latest_cache()
    d = _load_cache(path)
    dataset_id = path.stem
    role, split = d["role"].astype(str), d["split"].astype(str)
    fit = np.isin(role, list(FIT_ROLES))
    tr = fit & (split == "TRAIN"); dv = fit & (split == "DEVELOPMENT_VALIDATION")
    Xf_tr, Xf_dv = d["X_feat"][tr].astype(np.float64), d["X_feat"][dv].astype(np.float64)
    Xs_tr, Xs_dv = d["X_seq"][tr], d["X_seq"][dv]
    yfav_tr, yfav_dv = d["y_fav_first"][tr], d["y_fav_first"][dv]
    yret_tr, yret_dv = d["y_fwd_return_net"][tr], d["y_fwd_return_net"][dv]
    window, n_feat = Xs_tr.shape[1], Xs_tr.shape[2]
    print(f"train: TRAIN={tr.sum():,} DEV={dv.sum():,}  window={window} n_feat={n_feat}")

    store = ArtifactStore(); registry = LearningModelRegistry()
    try:
        man = json.loads((Path("reports/atpi") / "dataset_build_summary.json").read_text())
        dchk = man.get("manifest_checksum", "")
    except Exception:  # noqa: BLE001
        dchk = ""
    registered = []
    metrics = {"dataset": dataset_id, "n_train": int(tr.sum()), "n_dev": int(dv.sum())}

    # ---- M9.4: train temporal autoencoder ------------------------------------------------------
    t0 = time.time()
    ae = TemporalAutoencoder(window, n_feat, latent_dim=args.latent, enc_hidden=64,
                             config=TrainConfig(epochs=args.epochs, batch_size=2048,
                                                learning_rate=1e-3, patience=6))
    fr = ae.fit_sequences(Xs_tr, Xs_dv)
    emb_tr, emb_dv = ae.encode(Xs_tr), ae.encode(Xs_dv)
    recon_dv = ae.reconstruct(Xs_dv); Zdv_flat = ae.standardize_flat(Xs_dv.reshape(len(Xs_dv), -1))
    ae_mse = float(np.mean((recon_dv - Zdv_flat) ** 2))
    ae_naive = float(np.mean((Zdv_flat - Zdv_flat.mean(0)) ** 2))
    metrics["autoencoder"] = {"device": ae.device, "epochs_run": fr.epochs_run,
                              "recon_mse_dev": ae_mse, "naive_mse_dev": ae_naive,
                              "recon_skill": 1.0 - ae_mse / ae_naive, "latent_dim": args.latent,
                              "train_seconds": round(time.time() - t0, 1)}
    registered.append(_register_model(
        store, registry, ModelCard, ModelMaturity.TRAINED.value, model_id="atpi_temporal_autoencoder",
        model_type="atpi_temporal_autoencoder", arch=f"mlp_ae[{window*n_feat}-64-{args.latent}-64-{window*n_feat}]",
        framework="mlx", weights=ae.params(), hyperparams={"latent": args.latent, "window": window},
        val_metrics=metrics["autoencoder"], dataset_id=dataset_id, dataset_checksum=dchk, seed=7))
    print(f"  AE: recon_skill={metrics['autoencoder']['recon_skill']:+.3f} device={ae.device}")

    # ---- H1: does the embedding add predictive info beyond features? ---------------------------
    def _barrier_auc_ic(Xtr, Xdv):
        gb = HistGradientBoostingClassifier(max_depth=4, max_iter=200, learning_rate=0.05,
                                            l2_regularization=1.0).fit(Xtr, yfav_tr)
        p = gb.predict_proba(Xdv)[:, 1]
        return _auc(yfav_dv, p), _rank_corr(yret_dv, p), classification_metrics(yfav_dv, p)["brier"]

    auc_f, ic_f, br_f = _barrier_auc_ic(Xf_tr, Xf_dv)
    auc_fe, ic_fe, br_fe = _barrier_auc_ic(np.hstack([Xf_tr, emb_tr]), np.hstack([Xf_dv, emb_dv]))
    h1 = {"barrier_auc_features": auc_f, "barrier_auc_features_plus_embedding": auc_fe,
          "incremental_auc": auc_fe - auc_f, "return_ic_features": ic_f,
          "return_ic_features_plus_embedding": ic_fe, "brier_features": br_f,
          "brier_features_plus_embedding": br_fe,
          "H1_verdict": ("embedding adds predictive info (incremental AUC > 0.01)"
                         if (auc_fe - auc_f) > 0.01 else
                         "embedding adds NO material predictive info beyond existing features")}
    metrics["H1_representation_value"] = h1
    (OUT / "representation_evaluation.json").write_text(json.dumps(h1, indent=2, default=str))
    print(f"  H1: AUC feat={auc_f:.4f} feat+emb={auc_fe:.4f} (incr {auc_fe-auc_f:+.4f}) -> {h1['H1_verdict']}")

    # ---- M9.6: probabilistic neural models (barrier prob + return quantiles) -------------------
    clf = MLXBinaryClassifier(n_feat * 0 + Xf_tr.shape[1],
                              config=TrainConfig(epochs=args.epochs, batch_size=2048,
                                                 learning_rate=1e-3, hidden=(64, 32), patience=6))
    clf.fit(Xf_tr, yfav_tr.astype(np.float64), X_val=Xf_dv, y_val=yfav_dv.astype(np.float64))
    pc = clf.predict(Xf_dv)
    clf_metrics = classification_metrics(yfav_dv, pc); clf_metrics["auc"] = _auc(yfav_dv, pc)
    clf_metrics["return_ic"] = _rank_corr(yret_dv, pc)
    metrics["barrier_classifier"] = clf_metrics
    registered.append(_register_model(
        store, registry, ModelCard, ModelMaturity.TRAINED.value, model_id="atpi_barrier_classifier",
        model_type="atpi_barrier_classifier", arch=f"mlx_mlp[{Xf_tr.shape[1]}-64-32-1]", framework="mlx",
        weights=clf.params(), hyperparams={"hidden": [64, 32]}, val_metrics=clf_metrics,
        dataset_id=dataset_id, dataset_checksum=dchk, seed=7))
    print(f"  barrier clf (MLX): auc={clf_metrics['auc']:.4f} brier={clf_metrics['brier']:.4f} "
          f"return_ic={clf_metrics['return_ic']:+.4f}")

    qr = MLXQuantileRegressor(Xf_tr.shape[1],
                              config=TrainConfig(epochs=args.epochs, batch_size=2048,
                                                 learning_rate=1e-3, hidden=(64, 32), patience=6,
                                                 quantiles=(0.1, 0.5, 0.9)))
    qr.fit(Xf_tr, yret_tr, X_val=Xf_dv, y_val=yret_dv)
    qp = qr.predict(Xf_dv)
    qr_metrics = regression_metrics(yret_dv, qp)
    # monotonicity of quantiles (sorted per row)
    qout = qr._forward_np(Xf_dv)
    qr_metrics["quantile_monotonic_frac"] = float(np.mean(np.all(np.diff(np.sort(qout, axis=1), axis=1) >= -1e-6, axis=1)))
    metrics["return_quantile"] = qr_metrics
    registered.append(_register_model(
        store, registry, ModelCard, ModelMaturity.TRAINED.value, model_id="atpi_return_quantile",
        model_type="atpi_return_quantile", arch=f"mlx_mlp[{Xf_tr.shape[1]}-64-32-3]", framework="mlx",
        weights=qr.params(), hyperparams={"quantiles": [0.1, 0.5, 0.9]}, val_metrics=qr_metrics,
        dataset_id=dataset_id, dataset_checksum=dchk, seed=7))
    print(f"  return quantile (MLX): rank_ic={qr_metrics['rank_ic']:+.4f} dir_acc={qr_metrics['directional_accuracy']:.4f}")

    (OUT / "training_metrics.json").write_text(json.dumps(metrics, indent=2, default=str))
    (OUT / "trained_model_inventory.json").write_text(json.dumps(registered, indent=2, default=str))
    manifest = {"dataset_id": dataset_id, "models": [r["model_id"] for r in registered],
                "software_versions": _software_versions(), "trained_ns": time.time_ns(),
                "n_train": int(tr.sum()), "n_dev": int(dv.sum()), "note": "genuine SIP training; shadow-only"}
    (OUT / "training_manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
    print(f"registered {len(registered)} models; wrote training_metrics/representation_evaluation/"
          f"trained_model_inventory/training_manifest")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="atpi_research")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.set_defaults(func=cmd_build)
    b.add_argument("--timeframe", default="5Min"); b.add_argument("--horizon", type=int, default=12)
    b.add_argument("--window", type=int, default=20); b.add_argument("--stride", type=int, default=48)
    b.add_argument("--fav", type=float, default=0.005); b.add_argument("--adv", type=float, default=0.005)
    c = sub.add_parser("baselines"); c.set_defaults(func=cmd_baselines)
    t = sub.add_parser("train"); t.set_defaults(func=cmd_train)
    t.add_argument("--epochs", type=int, default=40); t.add_argument("--latent", type=int, default=16)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
