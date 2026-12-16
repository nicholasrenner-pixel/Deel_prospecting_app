"""Next-best accounts: the accounts whose signal vectors sit closest to one of your top 5."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from deel_signal.core.models import Company
from deel_signal.core.scoring import SIGNAL_LABELS, ScoringConfig, signal_points

FIT_LABELS = {"size": "ICP company size", "industry": "Target industry",
              "multi_country": "Hiring in several countries"}
LABELS: dict[str, str] = {**FIT_LABELS, **{str(k): v for k, v in SIGNAL_LABELS.items()}}


@dataclass
class Lookalike:
    company: Company
    like: Company  # the top-5 account it is most similar to
    similarity: float  # cosine, 0-1
    shared: list[str]  # what the two have most in common, strongest first


def vector(c: Company, cfg: ScoringConfig, now: datetime) -> dict[str, float]:
    """Each signal type at its decayed strength (0-1), plus the ICP fit facts."""
    v: dict[str, float] = {}
    for s in c.signals:
        rule = cfg.intent.get(s.type)
        if rule and rule.points > 0:
            v[s.type] = max(v.get(s.type, 0.0), signal_points(s, cfg, now) / rule.points)
    k = cfg.icp
    if c.employee_count and k.employee_min <= c.employee_count <= k.employee_max:
        v["size"] = 1.0
    if c.industry and c.industry.lower() in {i.lower() for i in k.target_industries}:
        v["industry"] = 1.0
    if len(c.open_roles_by_country) >= k.min_hiring_countries:
        v["multi_country"] = 1.0
    return v


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    dot = sum(a[k] * b[k] for k in a.keys() & b.keys())
    norm = math.sqrt(sum(x * x for x in a.values())) * math.sqrt(sum(x * x for x in b.values()))
    return dot / norm if norm else 0.0


def lookalikes(ranked: list[Company], cfg: ScoringConfig, now: datetime, top: int = 5,
               n: int = 5) -> list[Lookalike]:
    """ranked is best-first. Signals count before fit facts when explaining a match."""
    vecs = {c.id: vector(c, cfg, now) for c in ranked}
    seeds = ranked[:top]
    out = []
    for c in ranked[top:]:
        sim, like = max(((cosine(vecs[c.id], vecs[s.id]), s) for s in seeds),
                        key=lambda t: t[0], default=(0.0, None))
        if like is None or sim <= 0:
            continue
        a, b = vecs[c.id], vecs[like.id]
        common = sorted(a.keys() & b.keys(), key=lambda k: (k in FIT_LABELS, -a[k] * b[k]))
        out.append(Lookalike(c, like, round(sim, 2),
                             [LABELS[k] for k in common][:3]))
    return sorted(out, key=lambda x: -x.similarity)[:n]
