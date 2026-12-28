"""M1.4 step 1 — isolate scalar-vs-batched neural inference divergence on IDENTICAL observations.

This runs BEFORE any trajectory comparison. It reuses the immutable V11.1 checkpoint and
market store (read-only) and the original policy networks. It answers one question empirically:

    When the exact same observation is fed to the DDQN/Actor as a batch-of-1 (scalar reference)
    versus inside a larger batch (the V11.2 batched-Metal path), how far apart are the outputs,
    and does that distance ever flip the greedy action or cross a lot-sizing boundary?

It does NOT modify V10/V11.1 and writes only to a new output directory.

Outputs: <output>/diagnostic.json  (machine-readable) and prints a human summary.
"""
import argparse, json, os, sys, time
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evaluate import bind, digest, read  # read-only helpers, no mutation of originals

ACTIONS = 5  # keep in lockstep with research_v11_1/model.ACTIONS


def load(root, source, device):
    """Load the frozen policy exactly as evaluate.main does, with the same provenance checks."""
    api = bind(root)
    Store, DDQN, Actor, Env, Atlas, enable, round_trips, _Report, _post = api
    manifest = read(source / 'manifest.json'); c = manifest['config']
    sessions = read(source / 'sessions.json'); history = read(source / 'train.json')
    rl = read(source / 'forecast_registry.json')['rl_sessions']
    hashes = {p.name: digest(p) for p in (root / 'research_v11_1').glob('*.py')}
    if hashes != manifest['code_hashes']:
        raise ValueError('V11.1 source differs from checkpoint manifest; restore originals first')
    if not (source / 'market_store').is_dir():
        raise FileNotFoundError('original market_store required')
    store = Store(root, c, source); store.sessions = sessions
    store.symbols = manifest['symbols']; store.fingerprint = manifest['fingerprint']
    ck = (source / 'checkpoint.pt').resolve()
    z = torch.load(ck, map_location='cpu', weights_only=False, mmap=True)
    if z['config'] != c or z['sessions'] != sessions or z['fingerprint'] != store.fingerprint \
       or z['episodes_completed'] != len(history) or len(history) != c['episodes']:
        raise ValueError('checkpoint provenance mismatch')
    n = len(store.symbols); d = store.market(rl[0], 5).shape[-1]
    q = DDQN(d, n, c['width']).to(device); actor = Actor(d, n, c['width']).to(device)
    q.load_state_dict(z['models']['q'], strict=True)
    actor.load_state_dict(z['models']['actor'], strict=True)
    del z
    # Original evaluation leaves networks in train() mode (no dropout anywhere); preserve kernel parity.
    return api, store, c, q, actor, n


@torch.no_grad()
def infer(q, actor, device, market_slice, obs_list):
    """Return (q_values, masked_q, greedy_decision, actor_u) for a batch of obs sharing a market slice.

    market_slice: (N, d) float32 tensor already on device.
    obs_list: list of dicts with 'asset' (N,ASSETd), 'portfolio' (Gd), 'action_mask' (1+ACTIONS*N).
    """
    B = len(obs_list)
    x = market_slice.unsqueeze(0).expand(B, -1, -1).contiguous()
    a = torch.as_tensor(np.stack([o['asset'] for o in obs_list]), device=device)
    g = torch.as_tensor(np.stack([o['portfolio'] for o in obs_list]), device=device)
    mask = torch.as_tensor(np.stack([o['action_mask'] for o in obs_list]).astype(bool), device=device)
    values = q(x, (a, g))
    masked = values.masked_fill(~mask, -1e9)
    d = masked.argmax(1)
    u, _ = actor(x, (a, g), d, True)
    return (values.cpu().numpy(), masked.cpu().numpy(),
            d.cpu().numpy(), u.cpu().numpy())


def scalar_trajectory_obs(Env, Atlas, store, c, session, account, cost, frac, device, q, actor):
    """Run a single-account scalar reference trajectory; collect the real observation at each step.

    Returns list of (market_slice_tensor, obs_dict) plus the scalar greedy decision taken.
    """
    atlas = Atlas(c.get('atlas_command'), c['deadband'])
    env = Env(session, c, float(account), cost, frac, atlas, peak=float(account))
    o, _ = env.reset()
    stream = []
    done = False
    while not done:
        slice_t = torch.as_tensor(np.array(o['market']), device=device)
        vals, masked, d, u = infer(q, actor, device, slice_t, [o])
        stream.append(dict(market=slice_t, obs=o, decision=int(d[0]),
                           q=vals[0], masked=masked[0], u=u[0]))
        o, r, done, _, info = env.step({'decision': int(d[0]), 'params': u[0]})
    return stream


def top2_margin(masked_row):
    """Gap between the best and second-best *valid* masked Q value (reveals argmax fragility)."""
    v = np.sort(masked_row)[::-1]
    # drop the -1e9 sentinels
    valid = v[v > -1e8]
    if valid.size < 2:
        return np.inf
    return float(valid[0] - valid[1])


def analyse(stream, q, actor, device, batch_sizes, n_symbols):
    """For each collected obs, re-infer it alone (scalar) and replicated inside each batch size.

    Everything is bit-identical input; the only variable is the batch dimension / kernel path.
    """
    results = {bs: dict(q_absdiff=[], u_absdiff=[], margin=[], flips=0, flip_steps=[],
                        margin_le_qdiff=0) for bs in batch_sizes}
    # Scalar reference = batch of 1, recomputed deterministically here (not reusing the trajectory
    # pass, so the comparison is apples-to-apples under the same call site).
    for step, rec in enumerate(stream):
        slice_t = rec['market']
        obs = rec['obs']
        sv, smk, sd, su = infer(q, actor, device, slice_t, [obs])
        sv, smk, sd, su = sv[0], smk[0], int(sd[0]), su[0]
        margin = top2_margin(smk)
        for bs in batch_sizes:
            bv, bmk, bd, bu = infer(q, actor, device, slice_t, [obs] * bs)
            # compare the first replica (index 0) — identical input, different batch context
            qd = float(np.max(np.abs(bv[0] - sv)))
            ud = float(np.max(np.abs(bu[0] - su)))
            R = results[bs]
            R['q_absdiff'].append(qd)
            R['u_absdiff'].append(ud)
            R['margin'].append(margin)
            if int(bd[0]) != sd:
                R['flips'] += 1
                R['flip_steps'].append(dict(step=step, scalar=sd, batched=int(bd[0]),
                                            margin=margin, q_absdiff=qd))
            if margin <= qd:
                R['margin_le_qdiff'] += 1
    return results


def summarise(arr):
    a = np.asarray(arr, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return dict(n=0)
    return dict(n=int(a.size), max=float(a.max()), mean=float(a.mean()),
                p50=float(np.percentile(a, 50)), p99=float(np.percentile(a, 99)),
                min=float(a.min()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--source', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--sessions', type=int, nargs='+', default=[335, 587])
    ap.add_argument('--configs', type=str, nargs='+',
                    default=['10000,1,True', '25000,1,True', '821,1,True'])
    ap.add_argument('--batch-sizes', type=int, nargs='+', default=[1, 8, 44])
    ap.add_argument('--cpu', action='store_true', help='FP32 CPU reference (explicit, not a fallback)')
    args = ap.parse_args()

    device = 'cpu' if args.cpu else 'mps'
    if device == 'mps':
        if not torch.backends.mps.is_available() or os.getenv('PYTORCH_ENABLE_MPS_FALLBACK') == '1':
            raise RuntimeError('MPS required without silent fallback')
    torch.set_num_threads(1)
    root = HERE.parent
    source = args.source.resolve(); out = args.output.resolve()
    if out == source or source in out.parents or out in source.parents:
        raise ValueError('output must be separate from original run')
    out.mkdir(parents=True, exist_ok=True)

    print(f'Loading frozen policy on {device} ...', flush=True)
    api, store, c, q, actor, n = load(root, source, device)
    _, _, _, Env, Atlas, _, _, _, _ = api
    configs = [tuple(int(x) if x.isdigit() else (x == 'True') for x in s.split(',')) for s in args.configs]

    report = dict(device=device, torch_version=str(torch.__version__),
                  batch_sizes=args.batch_sizes, n_symbols=n, sessions={}, configs=[list(c_) for c_ in configs])
    t0 = time.perf_counter()
    for sid in args.sessions:
        session = store.episode(sid)
        report['sessions'][str(sid)] = {}
        for (account, cost, frac) in configs:
            key = f'{account},{cost},{frac}'
            print(f'session {sid} config {key}: scalar trajectory ...', flush=True)
            stream = scalar_trajectory_obs(Env, Atlas, store, c, session, account, cost, frac,
                                           device, q, actor)
            res = analyse(stream, q, actor, device, args.batch_sizes, n)
            summary = {}
            for bs, R in res.items():
                summary[str(bs)] = dict(
                    steps=len(stream),
                    q_absdiff=summarise(R['q_absdiff']),
                    u_absdiff=summarise(R['u_absdiff']),
                    top2_margin=summarise(R['margin']),
                    action_flips=R['flips'],
                    steps_margin_le_qdiff=R['margin_le_qdiff'],
                    first_flips=R['flip_steps'][:5],
                )
            report['sessions'][str(sid)][key] = summary
            for bs in args.batch_sizes:
                s = summary[str(bs)]
                print(f'  bs={bs:>3} steps={s["steps"]:>4} '
                      f'maxQΔ={s["q_absdiff"].get("max",0):.3e} '
                      f'maxUΔ={s["u_absdiff"].get("max",0):.3e} '
                      f'minMargin={s["top2_margin"].get("min",0):.3e} '
                      f'flips={s["action_flips"]} fragile_steps={s["steps_margin_le_qdiff"]}',
                      flush=True)
    report['elapsed_seconds'] = time.perf_counter() - t0
    (out / 'diagnostic.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    print('Wrote', out / 'diagnostic.json', flush=True)


if __name__ == '__main__':
    main()
