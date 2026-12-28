"""V12 M4/M5 — Bayesian inference subsystem (conjugate first; decay; hierarchy; change-point).

Mathematical methods translated from Bayesian Methods for Hackers (Ch 3 MCMC, Ch 5 loss, Ch 6 priors) —
concepts, not TFP code; TFP is NOT a dependency. Exact conjugate updates are used wherever sufficient
(per the directive); MCMC (mcmc.py) is reserved for non-conjugate cases. All pure-numpy / scipy.

Components:
  BetaBinomial         conjugate Beta(a,b) success model; posterior, credible interval, predictive.
  DecayedBetaBinomial  exponentially-DISCOUNTED counts (half-life) so stale evidence decays — adapts to
                       changing behavior; tracks effective sample size (ESS) under decay.
  hierarchical_shrink  empirical-Bayes shrinkage of per-group rates toward a pooled prior (no indiscriminate pooling).
  NormalInverseGamma   conjugate model for a return MEAN with unknown variance (expectancy + credible interval).
  bocpd_bernoulli      Bayesian online change-point detection on a 0/1 stream (edge-decay / regime shift).
Separation of prior / likelihood / posterior / posterior-predictive is explicit; an observation is never
folded into a posterior twice (caller passes each datum once).
"""
from __future__ import annotations
import numpy as np
from scipy.stats import beta as _beta, t as _t


class BetaBinomial:
    def __init__(self, a=1.0, b=1.0):
        self.a0, self.b0 = float(a), float(b)
        self.s, self.f = 0, 0                       # observed successes / failures (each counted once)

    def update(self, successes, failures):
        self.s += int(successes); self.f += int(failures); return self

    @property
    def a(self): return self.a0 + self.s
    @property
    def b(self): return self.b0 + self.f

    def posterior_mean(self): return self.a / (self.a + self.b)

    def posterior_var(self):
        a, b = self.a, self.b
        return a * b / ((a + b) ** 2 * (a + b + 1))

    def credible_interval(self, mass=0.95):
        lo = (1 - mass) / 2
        return [float(_beta.ppf(lo, self.a, self.b)), float(_beta.ppf(1 - lo, self.a, self.b))]

    def posterior_predictive_next(self):
        """P(next = success) under the posterior = posterior mean (Beta-Bernoulli)."""
        return self.posterior_mean()

    def effective_sample_size(self):
        return self.s + self.f


class DecayedBetaBinomial:
    """Exponentially-discounted Beta-Binomial: each new observation multiplies prior counts by `gamma`
    (gamma = 0.5**(1/half_life)). Stale evidence decays; the posterior tracks regime change. ESS is the
    discounted count sum (bounded by 1/(1-gamma))."""

    def __init__(self, a=1.0, b=1.0, half_life=60.0):
        self.a0, self.b0 = float(a), float(b)
        self.gamma = 0.5 ** (1.0 / float(half_life))
        self.sa, self.sb = 0.0, 0.0                 # discounted success / failure mass

    def observe(self, outcome):                     # outcome in {0,1}, one datum
        self.sa = self.gamma * self.sa + (1.0 if outcome else 0.0)
        self.sb = self.gamma * self.sb + (0.0 if outcome else 1.0)
        return self

    @property
    def a(self): return self.a0 + self.sa
    @property
    def b(self): return self.b0 + self.sb

    def posterior_mean(self): return self.a / (self.a + self.b)

    def credible_interval(self, mass=0.95):
        lo = (1 - mass) / 2
        return [float(_beta.ppf(lo, self.a, self.b)), float(_beta.ppf(1 - lo, self.a, self.b))]

    def effective_sample_size(self): return self.sa + self.sb


def hierarchical_shrink(group_s, group_n, prior_strength=None):
    """Empirical-Bayes shrinkage of per-group success rates toward the pooled rate. Returns shrunk means.
    prior_strength = pseudo-count toward the pool (auto ≈ pooled dispersion if None)."""
    group_s = np.asarray(group_s, float); group_n = np.asarray(group_n, float)
    pooled = group_s.sum() / max(group_n.sum(), 1.0)
    nu = prior_strength if prior_strength is not None else max(5.0, np.median(group_n[group_n > 0]) if (group_n > 0).any() else 5.0)
    return (group_s + nu * pooled) / (group_n + nu)


class NormalInverseGamma:
    """Conjugate posterior for a return series' MEAN with unknown variance (expectancy + CI)."""

    def __init__(self, mu0=0.0, kappa0=0.01, alpha0=2.0, beta0=1e-4):
        self.mu0, self.k0, self.a0, self.b0 = mu0, kappa0, alpha0, beta0
        self.n = 0; self.sum = 0.0; self.sumsq = 0.0

    def update(self, x):
        x = np.asarray(x, float)
        self.n += len(x); self.sum += x.sum(); self.sumsq += (x ** 2).sum(); return self

    def _post(self):
        n = self.n
        if n == 0:
            return self.mu0, self.k0, self.a0, self.b0
        xbar = self.sum / n
        kn = self.k0 + n
        mun = (self.k0 * self.mu0 + self.sum) / kn
        an = self.a0 + n / 2
        ss = self.sumsq - n * xbar ** 2
        bn = self.b0 + 0.5 * ss + 0.5 * self.k0 * n * (xbar - self.mu0) ** 2 / kn
        return mun, kn, an, bn

    def mean_credible_interval(self, mass=0.95):
        mun, kn, an, bn = self._post()
        scale = np.sqrt(bn / (an * kn)); df = 2 * an
        lo = (1 - mass) / 2
        return [float(mun + _t.ppf(lo, df) * scale), float(mun + _t.ppf(1 - lo, df) * scale)], float(mun)


def bocpd_bernoulli(stream, hazard=1 / 100.0, a=1.0, b=1.0):
    """Bayesian online change-point detection (Adams & MacKay) with a Beta-Bernoulli observation model
    on a 0/1 `stream`. Returns the MAP run-length at each step (a drop ⇒ a detected change-point)."""
    x = np.asarray([1 if v else 0 for v in stream], int)
    T = len(x)
    R = np.zeros((T + 1, T + 1))
    R[0, 0] = 1.0
    a_counts = np.array([a]); b_counts = np.array([b])
    map_rl = np.zeros(T, int)
    for t in range(1, T + 1):
        xi = x[t - 1]
        pred = (a_counts if xi == 1 else b_counts) / (a_counts + b_counts)   # predictive prob of obs
        growth = R[t - 1, :t] * pred * (1 - hazard)
        cp = (R[t - 1, :t] * pred * hazard).sum()
        R[t, 1:t + 1] = growth
        R[t, 0] = cp
        s = R[t, :t + 1].sum()
        if s > 0:
            R[t, :t + 1] /= s
        # update sufficient stats per run-length (grow, then prepend a fresh run)
        a_counts = np.concatenate([[a], a_counts + (xi == 1)])
        b_counts = np.concatenate([[b], b_counts + (xi == 0)])
        map_rl[t - 1] = int(np.argmax(R[t, :t + 1]))
    return map_rl
