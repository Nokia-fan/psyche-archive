"""Sparse propagation for role-preserving subject memories."""

from collections import defaultdict
import heapq
import math


RECENT_EFFORT_HALF_LIFE = 25.


def accessibility(previous, elapsed, half_life):
    return previous * math.exp2(-max(0.0, elapsed) / half_life)


def activate(seeds, neighbors, *, floor=.025, limit=96):
    """Best paths per independent cue, with competition at each departure node.

    The graph supplies ordered arcs and their learned strengths. It need not
    enumerate unrelated nodes. Revisiting a cycle cannot increase its score.
    Different cues keep separate contributions so a single cue cannot serve as
    both halves of an object match.
    """
    reached = defaultdict(dict)
    queue = [(-strength, cue, cue, (cue,)) for cue, strength in seeds.items()
             if strength >= floor]
    heapq.heapify(queue)
    while queue and len(reached) < limit:
        negative, cue, node, path = heapq.heappop(queue)
        score = -negative
        if cue in reached[node]:
            continue
        reached[node][cue] = (score, path)
        arcs = neighbors(node)
        # An isolated connection still attenuates. Extra available routes
        # divide the remaining activation instead of multiplying it.
        denominator = 1. + sum(arcs.values())
        for target, weight in arcs.items():
            value = score * weight / denominator
            if value >= floor and cue not in reached.get(target, {}):
                heapq.heappush(queue, (-value, cue, target, (*path, target)))
    return dict(reached)
