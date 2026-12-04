"""
xg.py -- a small, self-contained expected-goals model.

There is no free, official xG feed, so we build one from the shot data we
already have. It is a logistic regression that answers one question:

    Given where a shot was taken from, how it was taken, the game state,
    and whether it was a rebound -- how likely is it to be a goal?

Only shots ON GOAL (saves + goals) are used, because xG against a goalie
should measure the shots he actually had to stop. Missed shots are excluded
from both training and scoring.

The model is deliberately simple: a handful of features, L2 regularisation,
and Newton's method (IRLS) to fit. It is not a replacement for a commercial
model, but it is transparent, reproducible, and good enough to separate
"faced tough shots" from "let in soft ones".

Run directly to audit it:

    python pipeline\\xg.py
"""

import math
import sqlite3
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Wrist shots are the reference category, so they get no dummy column.
TYPE_ORDER = ["snap", "slap", "tip-in", "backhand", "deflected", "wrap-around", "other"]
STRENGTH_ORDER = ["PP", "SH"]          # EV is the reference category
NUM_CONT = 4                           # distance, distance^2, angle, angle^2

KNOWN_TYPES = {"wrist", "snap", "slap", "tip-in", "backhand", "deflected", "wrap-around"}


def type_group(shot_type):
    t = (shot_type or "").strip().lower()
    return t if t in KNOWN_TYPES else "other"


def raw_features(distance, angle, shot_type, strength, rebound):
    """The features for one shot, before standardisation."""
    d = max(0.0, min(float(distance or 0.0), 100.0)) / 10.0
    a = min(abs(float(angle or 0.0)), 90.0) / 45.0
    feats = [d, d * d, a, a * a, 1.0 if rebound else 0.0]
    group = type_group(shot_type)
    feats.extend(1.0 if group == name else 0.0 for name in TYPE_ORDER)
    feats.extend(1.0 if strength == name else 0.0 for name in STRENGTH_ORDER)
    return feats


def _solve(matrix, vector):
    """Gaussian elimination with partial pivoting (small matrices only)."""
    n = len(vector)
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            continue
        a[col], a[pivot] = a[pivot], a[col]
        pv = a[col][col]
        for j in range(col, n + 1):
            a[col][j] /= pv
        for r in range(n):
            if r == col:
                continue
            factor = a[r][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                a[r][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


def _design_row(model, raw):
    row = [1.0]
    for j in range(NUM_CONT):
        row.append((raw[j] - model["mean"][j]) / model["std"][j])
    row.extend(raw[NUM_CONT:])
    return row


def train(rows, l2=2.0, max_iters=30, tol=1e-7):
    """
    rows: list of (raw_feature_list, is_goal 0/1).
    Returns a model dict: mean, std, coef.
    """
    n = len(rows)
    if n < 50:
        raise ValueError("not enough shots to train an xG model")

    mean, std = [], []
    for j in range(NUM_CONT):
        values = [r[0][j] for r in rows]
        m = sum(values) / n
        var = sum((v - m) ** 2 for v in values) / n
        mean.append(m)
        std.append(math.sqrt(var) or 1.0)

    model = {"mean": mean, "std": std, "coef": None}
    X = [_design_row(model, raw) for raw, _ in rows]
    y = [1.0 if label else 0.0 for _, label in rows]
    k = len(X[0])
    beta = [0.0] * k

    for _ in range(max_iters):
        grad = [0.0] * k
        hess = [[0.0] * k for _ in range(k)]
        for xi, yi in zip(X, y):
            z = sum(b * v for b, v in zip(beta, xi))
            p = 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, z))))
            w = p * (1.0 - p)
            residual = yi - p
            for a in range(k):
                xa = xi[a]
                grad[a] += residual * xa
                wa = w * xa
                ha = hess[a]
                for b in range(a, k):
                    ha[b] += wa * xi[b]
        for a in range(k):
            for b in range(a):
                hess[a][b] = hess[b][a]
            if a > 0:  # ridge; leave the intercept unpenalised
                hess[a][a] += l2
                grad[a] -= l2 * beta[a]
        delta = _solve(hess, grad)
        for a in range(k):
            beta[a] += delta[a]
        if max(abs(d) for d in delta) < tol:
            break

    model["coef"] = beta
    return model


def predict(model, raw):
    z = sum(b * v for b, v in zip(model["coef"], _design_row(model, raw)))
    z = max(-35.0, min(35.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def train_from_db(conn):
    rows = []
    for r in conn.execute(
        """SELECT distance, angle, shot_type, strength, is_rebound, is_goal
           FROM shots
           WHERE event_type IN ('shot-on-goal', 'goal')"""
    ):
        rows.append((
            raw_features(r["distance"], r["angle"], r["shot_type"],
                         r["strength"], r["is_rebound"]),
            r["is_goal"],
        ))
    return train(rows)


def _main():
    conn = sqlite3.connect("data/goalie.db")
    conn.row_factory = sqlite3.Row

    started = time.time()
    model = train_from_db(conn)
    elapsed = time.time() - started

    labels = (["intercept"]
              + ["dist", "dist^2", "angle", "angle^2", "rebound"]
              + ["type:" + t for t in TYPE_ORDER]
              + ["str:" + s for s in STRENGTH_ORDER])
    print(f"Trained on {len(model['coef']) - 1} features in {elapsed:.1f}s\n")
    print("Coefficients (positive = more likely to score):")
    for name, coef in zip(labels, model["coef"]):
        print(f"  {name:16} {coef:+.4f}")

    print("\nCalibration by distance band:")
    bands = [(0, 10), (10, 20), (20, 35), (35, 50), (50, 200)]
    rows = conn.execute(
        """SELECT distance, angle, shot_type, strength, is_rebound, is_goal
           FROM shots WHERE event_type IN ('shot-on-goal', 'goal')"""
    ).fetchall()
    total_xg = total_goals = 0.0
    for lo, hi in bands:
        xg = goals = n = 0
        for r in rows:
            if lo <= (r["distance"] or 0) < hi:
                raw = raw_features(r["distance"], r["angle"], r["shot_type"],
                                   r["strength"], r["is_rebound"])
                xg += predict(model, raw)
                goals += r["is_goal"]
                n += 1
        total_xg += xg
        total_goals += goals
        print(f"  {lo:>3}-{hi:<3} ft  n={n:>6}  xG={xg:8.1f}  goals={goals:6}  "
              f"xG/shot={xg / n:.3f}  goal/shot={goals / n:.3f}")

    print(f"\nLeague totals: xG={total_xg:.1f}  goals={total_goals:.0f}  "
          f"(xG - goals = {total_xg - total_goals:+.1f})")


if __name__ == "__main__":
    _main()
