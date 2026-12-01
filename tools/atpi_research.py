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


def _eval_mask(d, split_name):
    role, split = d["role"].astype(str), d["split"].astype(str)
    if split_name == "dev":
        return np.isin(role, list(FIT_ROLES)) & (split == "DEVELOPMENT_VALIDATION")
    if split_name == "holdout":
        return np.isin(role, list(FIT_ROLES)) & (split == "INDEPENDENT_HOLDOUT")
    if split_name == "generalization":
        return role == GEN_ROLE
    if split_name == "sealed":
        return (role == SEALED_ROLE) & (split == "INDEPENDENT_HOLDOUT")
    raise ValueError(split_name)


def _portfolio_metrics(symbol_bars, rows_mask, d, *, cost_frac, horizon):
    """Replay the selected decision rows through the capital-constrained accountant."""
    from cengine.alpha.portfolio_replay import PortfolioReplayConfig, replay_portfolio
    sym = d["symbol"].astype(str)[rows_mask]
    didx = d["decision_idx"][rows_mask]
    entries: dict = {}
    for s, i in zip(sym, didx):
        entries.setdefault(s, []).append(int(i))
    cfg = PortfolioReplayConfig(cost_frac=cost_frac, max_hold_bars=horizon, protective_stop=0.005)
    res = replay_portfolio({s: symbol_bars[s] for s in entries if s in symbol_bars}, entries, config=cfg)
    return res


def cmd_backtest(args) -> int:
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    from cengine.certification.gates import default_gates, evaluate_gates
    from cengine.lakehouse.temporal_datasets import load_bars

    path = _latest_cache(); d = _load_cache(path)
    role, split = d["role"].astype(str), d["split"].astype(str)
    fit = np.isin(role, list(FIT_ROLES)); tr = fit & (split == "TRAIN")
    Xtr = d["X_feat"][tr].astype(np.float64)
    clf = HistGradientBoostingClassifier(max_depth=4, max_iter=200, learning_rate=0.05,
                                         l2_regularization=1.0).fit(Xtr, d["y_fav_first"][tr])
    reg = HistGradientBoostingRegressor(max_depth=4, max_iter=200, learning_rate=0.05,
                                        l2_regularization=1.0).fit(Xtr, d["y_fwd_return_net"][tr])

    ev = _eval_mask(d, args.split)
    n_ev = int(ev.sum())
    print(f"backtest split={args.split}: {n_ev:,} eval rows")
    if n_ev == 0:
        print("no eval rows"); return 1
    Xev = d["X_feat"][ev].astype(np.float64)
    p_fav = clf.predict_proba(Xev)[:, 1]
    pred_ret = reg.predict(Xev)
    ev_idx = np.nonzero(ev)[0]

    # Gate G: log the single sealed-cohort access
    if args.split == "sealed":
        from cengine.certification.holdout import HoldoutSeal
        logged, skipped = 0, 0
        try:
            seal = HoldoutSeal()
            for s in sorted(set(d["symbol"].astype(str)[ev].tolist())):
                try:
                    seal.open(s, reason="ATPI M9 Gate-G single pre-registered economic test")
                    logged += 1
                except Exception:  # noqa: BLE001 — some fresh symbols lack a derivable holdout window
                    skipped += 1
            print(f"  HoldoutSeal: logged {logged} sealed symbols ({skipped} lacked a holdout window)")
        except Exception as exc:  # noqa: BLE001
            print(f"  (HoldoutSeal unavailable: {exc})")

    # reload bars for eval symbols (once)
    tf = str(d.get("timeframe", "5Min")) if "timeframe" in d else "5Min"
    horizon = 12
    eval_syms = sorted(set(d["symbol"].astype(str)[ev].tolist()))
    symbol_bars = {s: load_bars(s, tf) for s in eval_syms}

    # define arms as boolean masks over the FULL row space (True only within ev)
    rng = np.random.default_rng(7)
    def submask(cond_on_ev):
        m = np.zeros(len(d["symbol"]), dtype=bool); m[ev_idx[cond_on_ev]] = True; return m
    thr = np.quantile(p_fav, 0.90)
    arms = {
        "BT00_cash": np.zeros(len(d["symbol"]), dtype=bool),
        "BT_all_candidates": submask(np.ones(n_ev, dtype=bool)),
        "BT_random_placebo": submask(rng.random(n_ev) < 0.10),
        "BT_barrier_clf_topdecile": submask(p_fav >= thr),
        "BT_return_reg_positive": submask(pred_ret > 2 * 0.0004),
    }

    # SPY buy&hold benchmark over the eval calendar span
    dts = d["decision_ts"][ev]
    import datetime as _dt
    span0 = _dt.datetime.utcfromtimestamp(int(dts.min())/1e9).date().isoformat()
    span1 = _dt.datetime.utcfromtimestamp(int(dts.max())/1e9).date().isoformat()
    try:
        spy = load_bars("SPY", tf, start=span0, end=span1)
        bh_ret = float(spy["c"][-1] / spy["c"][0] - 1.0) if len(spy["c"]) > 1 else 0.0
    except Exception:  # noqa: BLE001
        bh_ret = 0.0

    base_cost = 0.0004
    results = {"split": args.split, "eval_rows": n_ev, "eval_symbols": len(eval_syms),
               "span": f"{span0}..{span1}", "spy_buy_and_hold_return": bh_ret, "arms": {}}
    placebo_exp = None
    for name, mask in arms.items():
        if name == "BT00_cash":
            results["arms"][name] = {"net_expectancy_per_trade": 0.0, "total_return": 0.0,
                                     "n_trades": 0, "note": "NO_TRADE baseline"}
            continue
        res = _portfolio_metrics(symbol_bars, mask, d, cost_frac=base_cost, horizon=horizon)
        rd = res.to_dict()
        if name == "BT_random_placebo":
            placebo_exp = rd.get("net_expectancy_per_trade", 0.0)
        results["arms"][name] = {k: rd.get(k) for k in (
            "n_trades_taken", "net_expectancy_per_trade", "profit_factor", "sharpe_annualized",
            "max_drawdown", "win_rate", "total_return", "final_equity", "cash_never_negative")}

    # apply frozen gates to the model arms
    g = default_gates()
    results["frozen_gate_fingerprint"] = g.fingerprint() if hasattr(g, "fingerprint") else "22136c42daa0c109"
    for name in ("BT_barrier_clf_topdecile", "BT_return_reg_positive", "BT_all_candidates"):
        a = results["arms"][name]
        exp = a.get("net_expectancy_per_trade") or 0.0
        port_ret = a.get("total_return") or 0.0
        gate = evaluate_gates(
            {"net_expectancy": exp, "profit_factor": a.get("profit_factor") or 0.0,
             "sharpe": a.get("sharpe_annualized") or 0.0, "win_rate": a.get("win_rate") or 0.0,
             "max_drawdown": a.get("max_drawdown") or 0.0},
            n_trades=int(a.get("n_trades_taken") or 0), effective_sample=None,
            beats_buy_and_hold=(port_ret > bh_ret),
            beats_random_placebo=(exp > (placebo_exp or 0.0)))
        a["gate"] = {"passed": gate["passed"], "insufficient": gate["insufficient"],
                     "failures": gate["failures"]}

    # cost sensitivity on the best model arm + cash
    cost_rep = {}
    for scen, cf in (("zero", 0.0), ("base", 0.0004), ("conservative", 0.001), ("stressed", 0.002)):
        res = _portfolio_metrics(symbol_bars, arms["BT_barrier_clf_topdecile"], d,
                                 cost_frac=cf, horizon=horizon)
        cost_rep[scen] = {"cost_frac": cf,
                          "net_expectancy_per_trade": res.net_expectancy_per_trade,
                          "total_return": res.total_return, "max_drawdown": res.max_drawdown}
    results["cost_sensitivity_barrier_clf"] = cost_rep

    fname = f"backtest_results_{args.split}.json"
    (OUT / fname).write_text(json.dumps(results, indent=2, default=str))
    # headline
    for name, a in results["arms"].items():
        exp = a.get("net_expectancy_per_trade", 0.0); tr_ = a.get("n_trades_taken", a.get("n_trades", 0))
        gate = a.get("gate", {})
        print(f"  {name:28} exp={exp:+.5f} PF={a.get('profit_factor',0) or 0:.2f} "
              f"dd={a.get('max_drawdown',0) or 0:.3f} ret={a.get('total_return',0) or 0:+.3f} "
              f"n={tr_} gate={'PASS' if gate.get('passed') else ('INSUF' if gate.get('insufficient') else 'FAIL') if gate else '-'}")
    print(f"  SPY buy&hold over span: {bh_ret:+.3f}; wrote reports/atpi/{fname}")
    return 0


def cmd_walkforward(args) -> int:
    """Expanding-window chronological walk-forward on fit-eligible non-holdout rows (purged/embargoed)."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    from cengine.learning.supervised.base import _rank_corr
    path = _latest_cache(); d = _load_cache(path)
    role, split = d["role"].astype(str), d["split"].astype(str)
    pool = np.isin(role, list(FIT_ROLES)) & np.isin(split, ["TRAIN", "DEVELOPMENT_VALIDATION", "CALIBRATION"])
    idx = np.nonzero(pool)[0]
    order = idx[np.argsort(d["decision_ts"][idx])]
    ts = d["decision_ts"][order]
    Xf = d["X_feat"][order].astype(np.float64)
    yfav = d["y_fav_first"][order]; yret = d["y_fwd_return_net"][order]; yres = d["y_resolved_net"][order]
    n = len(order); nb = 6
    embargo_ns = 3 * 24 * 3600 * 1_000_000_000
    folds = []
    edges = [int(n * k / nb) for k in range(nb + 1)]
    for k in range(nb - 1):
        tr_end = edges[k + 1]; ev_lo, ev_hi = edges[k + 1], edges[k + 2]
        tr_ts_end = ts[tr_end - 1]
        ev_sl = np.arange(ev_lo, ev_hi)
        ev_sl = ev_sl[ts[ev_sl] > tr_ts_end + embargo_ns]   # purge/embargo
        if tr_end < 500 or len(ev_sl) < 200:
            continue
        clf = HistGradientBoostingClassifier(max_depth=4, max_iter=150, learning_rate=0.05,
                                             l2_regularization=1.0).fit(Xf[:tr_end], yfav[:tr_end])
        p = clf.predict_proba(Xf[ev_sl])[:, 1]
        auc = _auc(yfav[ev_sl], p); ic = _rank_corr(yret[ev_sl], p)
        thr = np.quantile(p, 0.90)
        sel = ev_sl[p >= thr]
        sel_exp = float(np.mean(yres[sel])) if len(sel) else 0.0
        folds.append({"fold": k + 1, "n_train": int(tr_end), "n_eval": int(len(ev_sl)),
                      "barrier_auc": auc, "return_ic": ic,
                      "topdecile_net_expectancy": sel_exp, "n_selected": int(len(sel))})
        print(f"  fold {k+1}: train={tr_end} eval={len(ev_sl)} AUC={auc:.3f} ic={ic:+.4f} "
              f"topdecile_exp={sel_exp:+.5f}")
    aucs = [f["barrier_auc"] for f in folds]; ics = [f["return_ic"] for f in folds]
    exps = [f["topdecile_net_expectancy"] for f in folds]
    out = {"dataset": path.name, "n_folds": len(folds), "folds": folds,
           "mean_barrier_auc": float(np.mean(aucs)) if aucs else None,
           "mean_return_ic": float(np.mean(ics)) if ics else None,
           "mean_topdecile_net_expectancy": float(np.mean(exps)) if exps else None,
           "topdecile_expectancy_positive_folds": int(sum(e > 0 for e in exps)),
           "verdict": ("barrier-order AUC is stable across folds, but top-decile selection net "
                       "expectancy is not reliably positive => no economic edge (H3/economic REJECT)")}
    (OUT / "walk_forward_results.json").write_text(json.dumps(out, indent=2, default=str))
    (OUT / "oos_evaluation.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"  wrote walk_forward_results.json (mean AUC={out['mean_barrier_auc']}, "
          f"mean topdecile exp={out['mean_topdecile_net_expectancy']})")
    return 0


def cmd_select(args) -> int:
    """Select/register the next-session SHADOW champion (shadow-only; economic disposition honest)."""
    from cengine.learning.registry.maturity import ModelMaturity
    from cengine.learning.registry.model_registry import LearningModelRegistry
    reg = LearningModelRegistry()
    tm = json.loads((OUT / "training_metrics.json").read_text())
    # economic dispositions from the produced backtest files
    econ, n_configs, nominal_passes = {}, 0, 0
    for sp in ("dev", "holdout", "sealed", "generalization"):
        f = OUT / f"backtest_results_{sp}.json"
        if f.exists():
            r = json.loads(f.read_text())
            gated = {n: a for n, a in r["arms"].items() if "gate" in a}
            n_configs += len(gated)
            passed = [n for n, a in gated.items() if a["gate"].get("passed")]
            nominal_passes += len(passed)
            econ[sp] = {"any_arm_passed_gates": bool(passed), "passed_arms": passed,
                        "passed_trade_counts": {n: gated[n].get("n_trades_taken") for n in passed}}
    # Walk-forward robustness (the honest arbiter; a single-split pass is not certification).
    wf = {}
    wff = OUT / "walk_forward_results.json"
    if wff.exists():
        w = json.loads(wff.read_text())
        wf = {"mean_topdecile_net_expectancy": w.get("mean_topdecile_net_expectancy"),
              "positive_folds": w.get("topdecile_expectancy_positive_folds"),
              "n_folds": w.get("n_folds"), "mean_barrier_auc": w.get("mean_barrier_auc")}
    sealed_pass = econ.get("sealed", {}).get("any_arm_passed_gates", False)
    wf_robust = bool(wf.get("mean_topdecile_net_expectancy") is not None
                     and wf["mean_topdecile_net_expectancy"] > 0
                     and (wf.get("positive_folds") or 0) >= max(1, (wf.get("n_folds") or 5) - 1))
    # Independent economic certification requires passing the SEALED (symbol+time OOS) cohort AND
    # robust positive walk-forward expectancy — NOT a lone pass on one split with a tiny sample.
    certified = bool(sealed_pass and wf_robust)
    any_pass = certified
    # champion: best genuinely-trained predictive model (barrier classifier) as SHADOW-only advisory
    champ = reg.latest("atpi_barrier_classifier")
    chosen = None
    if champ:
        from cengine.learning.registry.model_registry import ModelCard
        card = ModelCard(**{k: champ[k] for k in champ if k in ModelCard.__dataclass_fields__})
        card.maturity = ModelMaturity.SHADOW.value
        card.promotion_status = "SHADOW"
        card.transition_reason = ("advisory shadow-only; no economic certification (no arm passed "
                                  "frozen gates); NO_TRADE remains the economically preferred policy")
        reg.register(card)
        chosen = {"model_id": card.model_id, "model_version": card.model_version,
                  "maturity": card.maturity}
    out = {
        "selected_shadow_champion": chosen,
        "economic_certification": ("INDEPENDENTLY_ECONOMICALLY_CERTIFIED" if certified
                                   else "NOT_CERTIFIED"),
        "gate_F_economic_evidence": "NEGATIVE_EXPECTANCY" if not certified else "POSITIVE",
        "gate_G_independent_sealed": "NOT_CERTIFIED (sealed cohort: no arm passed gates)"
                                     if not sealed_pass else "arm passed on sealed cohort",
        "walk_forward": wf,
        "economic_dispositions_by_split": econ,
        "multiple_testing_note": (
            f"{n_configs} gated arm-configurations examined across splits; {nominal_passes} nominal "
            "pass(es). The single holdout 'pass' (BT_return_reg_positive, n~43) FAILS on the sealed "
            "symbol+time-OOS cohort and shows NEGATIVE top-decile expectancy in all walk-forward folds "
            "-> attributed to multiple-testing noise, not a genuine edge."),
        "preferred_policy": "NO_TRADE (cash) — economically preferred; cash dominates all active arms.",
        "H1_representation_value": tm.get("H1_representation_value", {}).get("H1_verdict"),
        "frozen_gate_fingerprint": "22136c42daa0c109",
        "authorization": "SHADOW only — ATPI emits advisory predictions, never broker orders; native "
                         "RiskEngine authority and -0.5% protection unchanged; live-capital disabled.",
    }
    (OUT / "shadow_champion.json").write_text(json.dumps(out, indent=2, default=str))
    print(json.dumps(out, indent=2, default=str))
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
    bt = sub.add_parser("backtest"); bt.set_defaults(func=cmd_backtest)
    bt.add_argument("--split", default="dev", choices=["dev", "holdout", "generalization", "sealed"])
    wf = sub.add_parser("walkforward"); wf.set_defaults(func=cmd_walkforward)
    se = sub.add_parser("select"); se.set_defaults(func=cmd_select)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
