"""V12 M5 — minimal MCMC research subsystem + diagnostics (Ch 3 concepts).

Random-walk Metropolis-Hastings for NON-conjugate posteriors (conjugate cases use bayes.py exactly, per
the directive). Diagnostics: R-hat (Gelman-Rubin), effective sample size, acceptance rate. MCMC is
offline/async research only; the latency-sensitive path consumes cached conjugate summaries. No sampler
is reimplemented where a validated library would be used in production — this is a lightweight baseline.
"""
from __future__ import annotations
import numpy as np


def metropolis_hastings(log_post, init, n_samples=4000, step=0.5, seed=0, burn=1000):
    rng = np.random.default_rng(seed)
    x = np.atleast_1d(np.asarray(init, float)); d = len(x)
    lp = log_post(x); chain = np.zeros((n_samples, d)); acc = 0
    for i in range(n_samples + burn):
        prop = x + rng.normal(0, step, d)
        lpp = log_post(prop)
        if np.log(rng.random()) < lpp - lp:
            x, lp = prop, lpp; acc += 1
        if i >= burn:
            chain[i - burn] = x
    return chain, acc / (n_samples + burn)


def rhat(chains):
    """Gelman-Rubin R-hat across chains: (m, n) array per parameter. ~1.0 at convergence."""
    chains = np.asarray(chains)              # (m chains, n draws)
    m, n = chains.shape
    bm = chains.mean(1); gm = bm.mean()
    B = n / (m - 1) * np.sum((bm - gm) ** 2)
    W = np.mean(chains.var(1, ddof=1))
    var = (n - 1) / n * W + B / n
    return float(np.sqrt(var / W)) if W > 0 else float("nan")


def ess(chain, max_lag=200):
    """Effective sample size from autocorrelation (single chain, 1-D)."""
    x = np.asarray(chain, float); x = x - x.mean(); n = len(x)
    if x.std() == 0:
        return float(n)
    acf = np.correlate(x, x, "full")[n - 1:] / (np.arange(n, 0, -1) * x.var())
    s = 1.0
    for k in range(1, min(max_lag, n)):
        if acf[k] < 0:
            break
        s += 2 * acf[k]
    return float(n / s)
