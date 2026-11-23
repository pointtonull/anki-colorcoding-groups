"""Recommend how to reorganise word groups from the words' embeddings: move a word to another group, join two groups,
split one in two, place words that have no group.

Anki-free and standard library only (like palette.py): Anki ships no numpy, and a vocabulary is a few hundred words.

Nothing here knows what the numbers mean, so every test is *relative*, never an absolute distance (those differ per
embedding model). Everything is judged against the user's own groups:

* **Move**: the simplified silhouette of a word, (a - b) / max(a, b), where a is its distance to its own group's
  centroid (without the word itself) and b to the nearest other centroid. Positive means it is nearer another group.
* **Place an ungrouped word**: the same, between its best and second-best group: a clear winner, not a coin toss.
* **Merge**: two groups whose centroids are closer than `MERGE_RATIO` times the *yardstick*, the median distance from
  a group to its nearest neighbour among the user's own groups: "closer than your groups usually are".
* **Split**: a group that falls into two parts of at least `MIN_PART` words which do not overlap (each word looks more
  like its own part) and are at least `SPLIT_RATIO` yardsticks apart: "as different as your groups usually are".

Merges, splits and the yardstick are measured on the groups as they would stand once the recommended moves are made
(the order `apply` works in). Otherwise a misfiled word drags two centroids together and the yardstick down with them:
on the invented vocabulary with thirteen planted misfiles that alone turned a borderline split into a "likely" one.
Only the moves that pass the sensitivity in question count as made: a borderline move that the user will not see must
not shrink a group and hide its split. So the groups are rebuilt once per sensitivity, and a merge or a split keeps the
strictest one at which it holds.

Each recommendation carries the strictest preset it passes (`LEVELS`: clear, likely, borderline), and `analyse(level)`
returns exactly the recommendations of `analyse(LENIENT)` whose level is at most `level` (merges compared as unordered
pairs: which group joins which can flip with the sizes). A caller therefore computes once at the most lenient level and
filters, as the dialog does when its sensitivity changes. Calibrated on one real model (qwen3-embedding-8b) and an invented
vocabulary of 14 groups with planted mistakes: the ten clear misfiles scored 0.37 or more, two of the three subtle ones
0.05 and 0.09; the one deliberately mixed group was split in 11 of 11 variants (leaving each of its words out in turn)
and no coherent group was split at "clear" or "likely" in 136 such variants (8 at "borderline"). Other models may want
other numbers: the thresholds are the only knobs and live at the top of this file.

`analyse` works on parallel lists (a group name per word, "" for none, and a vector per word) and returns indexes into
them. `apply` turns the recommendations a user left ticked into new groups and entries; it never needs the analysis
to have run in the same session, and every subset of recommendations applies cleanly (see `apply`).
"""
import math
import statistics
from dataclasses import dataclass, field
from itertools import combinations
from operator import mul

if __package__:  # inside Anki the add-on is a package; the unit tests import the modules one by one
    from . import palette
else:
    import palette

LEVELS = ("clear", "likely", "borderline")  # strictest first; a recommendation's `level` indexes this
LENIENT = len(LEVELS) - 1

MOVE_SILHOUETTE = (0.30, 0.15, 0.05)  # at least
ASSIGN_SILHOUETTE = (0.35, 0.20, 0.10)  # at least
MERGE_RATIO = (0.50, 0.65, 0.85)  # centroid distance / yardstick, at most
SPLIT_RATIO = (1.10, 1.00, 0.85)  # halves' centroid distance / yardstick, at least
SPLIT_OVERLAP = (0.20, 0.25, 0.35)  # share of a part's words that are about as near the other part, at most
OVERLAP_SILHOUETTE = -0.15  # "about as near": a silhouette above this

MIN_SOURCE = 3  # a group needs this many words before its own words can be judged
MIN_SPLIT_GROUP = 6
MIN_PART = 3
MAX_SPLIT_GROUP = 300  # the pairwise similarities of one group are n * n / 2 dot products
MIN_YARDSTICK_GROUPS = 5  # groups of two words or more needed to know what "usually" means: with fewer, a couple of
# near-twins are most of the sample and the median collapses to nothing (merges and splits are then not offered)
SPLIT_SEEDS = 4  # farthest-first words whose pairs seed the 2-means runs
SPLIT_ITERATIONS = 20
_EPSILON = 1e-12

KIND_ORDER = {"merge": 0, "split": 1, "move": 2, "assign": 3}


@dataclass
class Recommendation:
    kind: str  # "move" | "assign" | "merge" | "split"
    level: int  # index into LEVELS: the strictest preset this passes
    score: float  # stronger is larger; orders the recommendations of one kind
    items: tuple = ()  # move/assign: (item,). split: the items leaving `source`. Indexes into analyse()'s lists
    source: str = ""  # move/split: the group the items leave. merge: the group that disappears. assign: ""
    target: str = ""  # move/assign/merge: the group that receives
    name: str = ""  # split: the new group's name; the caller proposes one and may let the user edit it
    evidence: dict = field(default_factory=dict)  # for the explanation shown to the user; see each producer


# --- vectors ----------------------------------------------------------------------------------------------------

def _dot(a, b):
    return sum(map(mul, a, b))


def _unit(vector):
    """The vector scaled to length 1, or None for an empty or all-zero one (it says nothing about meaning)."""
    if not vector:
        return None
    length = math.sqrt(_dot(vector, vector))
    return None if length < _EPSILON else [x / length for x in vector]


def _add(vectors):
    total = list(vectors[0])
    for vector in vectors[1:]:
        total = [x + y for x, y in zip(total, vector)]
    return total


def _silhouette(a, b):
    """(a - b) / max(a, b): positive when b is the smaller distance, 0 for a tie. Scale-free, in -1..1."""
    widest = max(a, b)
    return 0.0 if widest < _EPSILON else (a - b) / widest


def _level(value, thresholds, cap, at_least):
    """The strictest preset (index) that `value` passes, or None if it passes none up to `cap`."""
    for level in range(cap + 1):
        if (value >= thresholds[level]) if at_least else (value <= thresholds[level]):
            return level
    return None


class _Groups:
    """The groups as sums of unit vectors: the centroid's direction is all that cosine needs, and a word's distance to
    its own group without itself follows from the sum, with no second pass over the group."""

    def __init__(self, labels, units):
        self.members = {}
        for item, name in enumerate(labels):
            if name and units[item] is not None:
                self.members.setdefault(name, []).append(item)
        self.names = sorted(self.members, key=lambda name: (name.lower(), name))
        self.sums = {name: _add([units[i] for i in self.members[name]]) for name in self.names}
        self.norm2 = {name: _dot(self.sums[name], self.sums[name]) for name in self.names}

    def size(self, name):
        return len(self.members[name])

    def distance(self, a, b):
        """Cosine distance between two groups' centroids."""
        denominator = math.sqrt(self.norm2[a] * self.norm2[b])
        return 1.0 if denominator < _EPSILON else 1.0 - _dot(self.sums[a], self.sums[b]) / denominator

    def distance_to_group(self, name, dot):
        """Cosine distance from a word that is not in `name` to its centroid; `dot` is sums[name] . the word."""
        length = math.sqrt(self.norm2[name])
        return 1.0 if length < _EPSILON else 1.0 - dot / length

    def distance_to_own(self, name, dot):
        """Cosine distance from a member to the centroid of its group without it; None for a group of one."""
        if self.size(name) < 2:
            return None
        rest = self.norm2[name] - 2.0 * dot + 1.0  # |sum - unit|^2, the unit vector having length 1
        return 1.0 if rest < _EPSILON else 1.0 - (dot - 1.0) / math.sqrt(rest)

    def yardstick(self):
        """The median distance from a group to its nearest neighbour, over the groups of two words or more: what
        "usually" separates two of this user's groups. None when there are too few to say."""
        sized = [name for name in self.names if self.size(name) >= 2]
        if len(sized) < MIN_YARDSTICK_GROUPS:
            return None
        nearest = [min(self.distance(a, b) for b in sized if b != a) for a in sized]
        value = statistics.median(nearest)
        return value if value > _EPSILON else None


# --- the recommendations ----------------------------------------------------------------------------------------

def analyse(labels, vectors, level=LENIENT):
    """Every recommendation that passes at `level` or stricter, strongest kinds first (merges, then splits, moves and
    placements, each strongest first).

    `labels[i]` is the group of word i ("" or a name no word belongs to: none) and `vectors[i]` its embedding (None
    or all zeros: the word is left out). Needs no group names beyond the labels. Filtering the result of
    `analyse(..., LENIENT)` by `level` gives the same recommendations as asking for `level` (the module docstring says
    why that holds)."""
    units = [_unit(vector) for vector in vectors]
    groups = _Groups(labels, units)
    if not groups.names:
        return []
    recommendations = []

    # moves, and ungrouped words that clearly belong somewhere
    for item, unit in enumerate(units):
        if unit is None:
            continue
        dots = {name: _dot(groups.sums[name], unit) for name in groups.names}
        own = labels[item]  # "" for an ungrouped word; any other label has members, this word being one
        if own:
            if groups.size(own) < MIN_SOURCE:
                continue
            a = groups.distance_to_own(own, dots[own])
            candidates = [(groups.distance_to_group(name, dots[name]), name) for name in groups.names
                          if name != own]
            if not candidates:
                continue
            b, target = min(candidates)
            score, thresholds, kind = _silhouette(a, b), MOVE_SILHOUETTE, "move"
        else:
            candidates = sorted((groups.distance_to_group(name, dots[name]), name) for name in groups.names)
            if len(candidates) < 2:
                continue
            (best, target), (second, _) = candidates[0], candidates[1]
            score, thresholds, kind = _silhouette(second, best), ASSIGN_SILHOUETTE, "assign"
        found = _level(score, thresholds, level, at_least=True)
        if found is not None:
            recommendations.append(Recommendation(kind, found, score, (item,), own, target))

    for recommendation in recommendations:
        _explain_move(recommendation, units, groups)

    # Merges, splits and the yardstick are judged on the groups as they stand once the moves are made (the order
    # `apply` works in): a misfiled word drags two centroids towards each other and the yardstick down with them.
    # Only the moves that pass the sensitivity being judged count as made: at "likely" a borderline move is not on the
    # list, so it must not change the groups the other recommendations are judged on. One pass per sensitivity, each
    # structural recommendation keeping the strictest one where it holds, makes analysing at a level give exactly the
    # recommendations of the lenient analysis that are at that level or stricter.
    structural = {}
    for at in range(level + 1):
        leaving = {r.items[0] for r in recommendations if r.kind == "move" and r.level <= at}
        after = _Groups(["" if item in leaving else label for item, label in enumerate(labels)], units)
        yardstick = after.yardstick()
        if yardstick is None:
            continue
        names = [r.name for r in structural.values() if r.kind == "split"]
        for found in _merges(after, units, yardstick, at) + _splits(after, units, yardstick, at, names):
            key = ("merge", frozenset((found.source, found.target))) if found.kind == "merge" else ("split", found.source)
            if key not in structural:
                found.level = at
                structural[key] = found
    merges = [r for r in structural.values() if r.kind == "merge"]
    recommendations = _without_covered_moves(recommendations, merges) + list(structural.values())

    recommendations.sort(key=lambda r: (KIND_ORDER[r.kind], r.level, -r.score))
    return recommendations


def _explain_move(recommendation, units, groups):
    """The words that make the move believable: the ones nearest to this word in the group it would join, and in the
    one it leaves (item indexes, nearest first)."""
    item = recommendation.items[0]

    def nearest(name):
        others = [other for other in groups.members.get(name, ()) if other != item]
        return sorted(others, key=lambda other: -_dot(units[item], units[other]))[:3]

    recommendation.evidence = {"near_target": nearest(recommendation.target),
                               "near_source": nearest(recommendation.source) if recommendation.source else []}


def _merges(groups, units, yardstick, level):
    found = []
    for a, b in combinations(groups.names, 2):
        ratio = groups.distance(a, b) / yardstick
        passed = _level(ratio, MERGE_RATIO, level, at_least=False)
        if passed is None:
            continue
        # the smaller group joins the larger one; at equal size the name decides, so that the choice is stable
        source, target = sorted((a, b), key=lambda name: (groups.size(name), name.lower(), name))
        closest = sorted(groups.members[source],
                         key=lambda item: -_dot(units[item], groups.sums[target]))[:3]
        found.append(Recommendation("merge", passed, -ratio, (), source, target,
                                    evidence={"ratio": ratio, "examples": closest}))
    return found


def _without_covered_moves(recommendations, merges):
    """A move between two groups that are recommended for joining is part of the join (when the join is at least as
    sure as the move), so it is not listed twice."""
    joined = {frozenset((m.source, m.target)): m.level for m in merges}
    return [r for r in recommendations
            if not (r.kind == "move" and joined.get(frozenset((r.source, r.target)), LENIENT + 1) <= r.level)]


# --- splitting a group ------------------------------------------------------------------------------------------

def _gram(vectors):
    n = len(vectors)
    gram = [[1.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            gram[i][j] = gram[j][i] = _dot(vectors[i], vectors[j])
    return gram


def _two_means(gram, seeds):
    """Spherical 2-means on the similarity matrix: each part is a sum of words, so a word's similarity to a part is a
    row sum and no vector is touched again. Returns the two parts (lists of positions) or None if one empties."""
    n = len(gram)
    parts, assignment = [[seeds[0]], [seeds[1]]], None
    for _ in range(SPLIT_ITERATIONS):
        lengths = [math.sqrt(max(sum(gram[j][k] for j in part for k in part), _EPSILON)) for part in parts]
        updated = [max((0, 1), key=lambda c: sum(gram[i][j] for j in parts[c]) / lengths[c]) for i in range(n)]
        if updated == assignment:
            break
        assignment = updated
        parts = [[i for i in range(n) if assignment[i] == c] for c in (0, 1)]
        if not parts[0] or not parts[1]:
            return None
    return parts


def _best_split(gram):
    """The best valid 2-way split (both parts of at least MIN_PART words) over several seedings, or None. Seeds are
    the words farthest from the group's centre and from each other, in every pair: one outlier as a seed would only
    cut that outlier off."""
    n = len(gram)
    centre = [sum(row) for row in gram]  # proportional to each word's similarity to the group's centroid
    seeds = [min(range(n), key=centre.__getitem__)]
    while len(seeds) < min(SPLIT_SEEDS, n):
        seeds.append(max(range(n), key=lambda i: min(1.0 - gram[i][j] for j in seeds)))
    best = None
    for pair in combinations(seeds, 2):
        parts = _two_means(gram, pair)
        if parts is None or min(len(part) for part in parts) < MIN_PART:
            continue
        lengths = [math.sqrt(sum(gram[j][k] for j in part for k in part)) for part in parts]
        cost = sum(1.0 - sum(gram[i][j] for j in part) / length for part, length in zip(parts, lengths) for i in part)
        if best is None or cost < best[0]:
            best = (cost, parts)
    return None if best is None else best[1]


def _part_statistics(gram, parts):
    """(overlap shares, distance between the parts, row sums per part). A part's overlap is the share of its words
    that are not clearly nearer their own part than the other one (silhouette above OVERLAP_SILHOUETTE)."""
    n = len(gram)
    rows = [[sum(gram[i][j] for j in part) for part in parts] for i in range(n)]
    squares = [sum(rows[i][k] for i in parts[k]) for k in (0, 1)]  # |sum of the part|^2
    overlaps = []
    for k, other in ((0, 1), (1, 0)):
        blurred = 0
        for i in parts[k]:
            rest = squares[k] - 2.0 * rows[i][k] + 1.0
            a = 1.0 - (rows[i][k] - 1.0) / math.sqrt(max(rest, _EPSILON))
            b = 1.0 - rows[i][other] / math.sqrt(max(squares[other], _EPSILON))
            blurred += _silhouette(a, b) > OVERLAP_SILHOUETTE
        overlaps.append(blurred / len(parts[k]))
    between = sum(rows[i][1] for i in parts[0])
    apart = 1.0 - between / math.sqrt(max(squares[0] * squares[1], _EPSILON))
    return overlaps, apart, rows


def _splits(groups, units, yardstick, level, proposed=()):
    """`proposed`: names already proposed for other splits (by an earlier, stricter pass): not proposed again."""
    found, taken = [], set(groups.names) | set(proposed)
    for name in groups.names:
        items = groups.members[name]
        if not MIN_SPLIT_GROUP <= len(items) <= MAX_SPLIT_GROUP:
            continue
        gram = _gram([units[item] for item in items])
        parts = _best_split(gram)
        if parts is None:
            continue
        overlaps, apart, rows = _part_statistics(gram, parts)
        by_distance = _level(apart / yardstick, SPLIT_RATIO, level, at_least=True)
        by_overlap = _level(max(overlaps), SPLIT_OVERLAP, level, at_least=False)
        if by_distance is None or by_overlap is None:
            continue
        sizes = [(len(part), -min(part)) for part in parts]
        side = min((0, 1), key=sizes.__getitem__)  # the smaller part leaves; at a tie, the one without the first word
        central = sorted(parts[side], key=lambda i: -rows[i][side])
        proposal = unique_name(f"{name} 2", taken)  # only a proposal: the dialog lets the user rename it
        taken.add(proposal)
        found.append(Recommendation(
            "split", max(by_distance, by_overlap), apart / yardstick,
            tuple(items[i] for i in sorted(parts[side])), source=name, name=proposal,
            evidence={"ratio": apart / yardstick, "overlap": max(overlaps), "stays": len(parts[1 - side]),
                      "central": [items[i] for i in central[:3]]}))
    return found


# --- telling the user -------------------------------------------------------------------------------------------

def describe(recommendation, words, limit=3):
    """(what, why): two plain sentences for one recommendation. `words[i]` is the text shown for item i; at most
    `limit` example words are quoted."""
    r, e = recommendation, recommendation.evidence

    def quoted(items):
        return ", ".join(f"“{words[i]}”" for i in list(items)[:limit])

    if r.kind in ("move", "assign"):
        word = words[r.items[0]]
        what = f"Move “{word}” from {r.source} to {r.target}" if r.kind == "move" else f"Put “{word}” in {r.target}"
        why = f"Reads like {quoted(e.get('near_target', ()))} in {r.target}"
        if e.get("near_source"):
            why += f" more than like {quoted(e['near_source'])} in {r.source}"
        return what, why + "."
    if r.kind == "merge":
        why = (f"The two groups are closer than yours usually are ({e.get('ratio', 0):.0%} of the usual distance "
               f"between neighbouring groups)")
        if e.get("examples"):
            why += f"; {quoted(e['examples'])} from {r.source} would sit well in {r.target}"
        return f"Join {r.source} into {r.target}", why + "."
    if r.kind == "split":
        what = f"Split {len(r.items)} words off {r.source} into a new group"
        more = len(r.items) - limit
        listed = quoted(e.get("central", r.items)) + (f" and {more} more" if more > 0 else "")
        return what, f"{listed} resemble each other and not the {e.get('stays', '?')} words that stay in {r.source}."
    return r.kind, ""


# --- applying them ----------------------------------------------------------------------------------------------

def unique_name(wanted, taken):
    """`wanted`, or `wanted 2`, `wanted 3`... if that name is taken. An empty name becomes "New group"."""
    wanted = " ".join((wanted or "").split()) or "New group"
    name, number = wanted, 1
    while name in taken:
        number += 1
        name = f"{wanted} {number}"
    return name


def apply(groups, entries, recommendations, lightness=palette.LIGHTNESS_DARK):
    """(groups, entries, applied): copies of `groups` ({name: {"color", "bold"}}) and `entries` ([{"word", "group"}])
    after the recommendations, and how many of each kind took effect ({"move": 2, ...}).

    The recommendations indexes refer to `entries` as analysed. Any subset applies cleanly: moves and placements run
    first, then splits, then merges; a merge's source is resolved through merges already made, so "A into B" and "B
    into C" end with everything in C; a recommendation whose words are no longer where it found them (or whose
    groups are gone) is skipped, never half-applied. A new group gets a colour in the widest gap of the wheel."""
    groups = {name: dict(value) if isinstance(value, dict) else {"color": value or "", "bold": False}
              for name, value in groups.items()}
    entries = [dict(entry) for entry in entries]
    applied = {}

    def count(kind):
        applied[kind] = applied.get(kind, 0) + 1

    def entry_at(item):
        return entries[item] if 0 <= item < len(entries) else None

    for r in (r for r in recommendations if r.kind in ("move", "assign")):
        entry = entry_at(r.items[0])
        if entry is None or r.target not in groups:
            continue
        here = entry.get("group", "")
        if (r.kind == "move" and here != r.source) or (r.kind == "assign" and here in groups):
            continue
        entry["group"] = r.target
        count(r.kind)

    for r in (r for r in recommendations if r.kind == "split"):
        leaving = [entry for entry in map(entry_at, r.items) if entry is not None and entry.get("group") == r.source]
        if not leaving:
            continue
        name = unique_name(r.name, groups)
        colours = [value.get("color", "") for value in groups.values()]
        groups[name] = {"color": palette.unused_color(colours, lightness), "bold": False}
        for entry in leaving:
            entry["group"] = name
        count("split")

    joined = {}

    def final(name):
        seen = set()
        while name in joined and name not in seen:
            seen.add(name)
            name = joined[name]
        return name

    for r in (r for r in recommendations if r.kind == "merge"):
        source, target = final(r.source), final(r.target)
        if source == target or source not in groups or target not in groups:
            continue
        for entry in entries:
            if entry.get("group") == source:
                entry["group"] = target
        del groups[source]
        joined[source] = target
        count("merge")
    return groups, entries, applied
