import itertools
import os
import random
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import palette  # noqa: E402
import regroup  # noqa: E402

DIM = 16


def point(axis, rng, noise=0.08):
    """A word about one meaning (a unit axis) with some noise: words of one group cluster around their axis."""
    vector = [rng.gauss(0, noise) for _ in range(DIM)]
    vector[axis] += 1.0
    return vector


def world(groups, seed=1):
    """{name: [axis of each word]} -> (labels, vectors)."""
    rng = random.Random(seed)
    labels, vectors = [], []
    for name, axes in groups.items():
        for axis in axes:
            labels.append(name)
            vectors.append(point(axis, rng))
    return labels, vectors


CLEAN = {"Alpha": [0] * 8, "Beta": [1] * 8, "Gamma": [2] * 8, "Delta": [3] * 8, "Epsilon": [4] * 8}  # five: enough
# groups for the merge and split tests to have a yardstick


def of_kind(recommendations, kind):
    return [r for r in recommendations if r.kind == kind]


def moves(recommendations):
    return {r.items[0]: (r.source, r.target) for r in of_kind(recommendations, "move")}


class MoveTests(unittest.TestCase):
    def test_coherent_groups_get_no_recommendation(self):
        for seed in range(5):
            labels, vectors = world(CLEAN, seed)
            self.assertEqual(regroup.analyse(labels, vectors), [], f"seed {seed}")

    def test_a_misfiled_word_is_sent_to_the_group_it_resembles(self):
        labels, vectors = world(CLEAN)
        labels[3] = "Beta"  # an Alpha word filed under Beta
        found = of_kind(regroup.analyse(labels, vectors), "move")
        self.assertEqual([(r.items, r.source, r.target) for r in found], [((3,), "Beta", "Alpha")])
        self.assertEqual(found[0].level, 0)
        self.assertGreater(found[0].score, 0.8)

    def test_the_evidence_names_the_nearest_words_of_both_groups(self):
        labels, vectors = world(CLEAN)
        labels[3] = "Beta"
        evidence = of_kind(regroup.analyse(labels, vectors), "move")[0].evidence
        self.assertEqual(len(evidence["near_target"]), 3)
        self.assertTrue(all(labels[i] == "Alpha" for i in evidence["near_target"]))
        self.assertTrue(all(labels[i] == "Beta" and i != 3 for i in evidence["near_source"]))

    def test_strongest_first(self):
        labels, vectors = world(CLEAN)
        labels[3], labels[10] = "Beta", "Gamma"
        vectors[10] = [0.7 * a + 0.3 * b for a, b in zip(vectors[10], vectors[0])]  # a muddier Beta word, filed in Gamma
        found = of_kind(regroup.analyse(labels, vectors), "move")
        self.assertEqual([r.items[0] for r in found][:1], [3])
        self.assertEqual([r.score for r in found], sorted((r.score for r in found), reverse=True))

    def test_a_word_between_two_groups_is_only_borderline_or_ignored(self):
        labels, vectors = world(CLEAN)
        vectors[0] = [0.55 * a + 0.5 * b for a, b in zip(vectors[0], vectors[8])]  # in Alpha, leaning to Beta
        strict = of_kind(regroup.analyse(labels, vectors, level=0), "move")
        self.assertEqual(strict, [])

    def test_levels_nest(self):
        labels, vectors = world({**CLEAN, "Alpha": [0] * 9 + [1], "Beta": [1] * 9 + [0]})
        lenient = regroup.analyse(labels, vectors, level=regroup.LENIENT)
        for level in range(regroup.LENIENT):
            strict = regroup.analyse(labels, vectors, level=level)
            self.assertTrue(all(r.level <= level for r in strict))
            lenient_keys = {(r.kind, r.items, r.source, r.target, r.level) for r in lenient}
            self.assertTrue({(r.kind, r.items, r.source, r.target, r.level) for r in strict} <= lenient_keys)

    def test_a_small_group_is_never_judged_from_the_inside(self):
        labels, vectors = world({**CLEAN, "Pair": [0, 1]})
        found = regroup.analyse(labels, vectors)
        self.assertEqual([r for r in found if r.kind == "move" and r.source == "Pair"], [])

    def test_a_group_of_one_gives_no_moves_and_is_not_a_yardstick(self):
        labels, vectors = world({**CLEAN, "Solo": [7]})
        self.assertEqual(regroup.analyse(labels, vectors), [])


class AssignTests(unittest.TestCase):
    def setUp(self):
        self.labels, self.vectors = world(CLEAN)
        self.rng = random.Random(9)

    def add(self, label, vector):
        self.labels.append(label)
        self.vectors.append(vector)
        return len(self.labels) - 1

    def test_an_ungrouped_word_about_one_group_is_placed_there(self):
        item = self.add("", point(2, self.rng))
        found = of_kind(regroup.analyse(self.labels, self.vectors), "assign")
        self.assertEqual([(r.items, r.source, r.target) for r in found], [((item,), "", "Gamma")])

    def test_a_word_about_something_new_has_no_home(self):
        self.add("", point(9, self.rng))
        self.assertEqual(of_kind(regroup.analyse(self.labels, self.vectors), "assign"), [])

    def test_a_word_half_way_between_two_groups_has_no_clear_home(self):
        self.add("", [a + b for a, b in zip(point(0, self.rng), point(1, self.rng))])
        self.assertEqual(of_kind(regroup.analyse(self.labels, self.vectors, level=0), "assign"), [])

    def test_ungrouped_words_never_count_as_a_group(self):
        for _ in range(4):
            self.add("", point(9, self.rng))
        self.assertEqual(regroup.analyse(self.labels, self.vectors), [])


class MergeTests(unittest.TestCase):
    def test_two_groups_about_the_same_thing_are_joined_the_smaller_into_the_larger(self):
        labels, vectors = world({**CLEAN, "Alpha too": [0] * 5})
        found = of_kind(regroup.analyse(labels, vectors), "merge")
        self.assertEqual([(r.source, r.target, r.level) for r in found], [("Alpha too", "Alpha", 0)])
        self.assertLess(found[0].evidence["ratio"], 0.2)
        examples = found[0].evidence["examples"]
        self.assertTrue(1 <= len(examples) <= 3)  # the closest words of the group that goes
        self.assertTrue(all(labels[i] == "Alpha too" for i in examples))

    def test_at_equal_size_the_name_decides(self):
        labels, vectors = world({**CLEAN, "Alpha": [0] * 6, "Zulu": [0] * 6})
        found = of_kind(regroup.analyse(labels, vectors), "merge")
        self.assertEqual([(r.source, r.target) for r in found], [("Alpha", "Zulu")])

    def test_the_moves_inside_a_pair_of_groups_to_be_joined_are_not_listed_too(self):
        labels, vectors = world({**CLEAN, "Alpha too": [0] * 8})
        found = regroup.analyse(labels, vectors)
        self.assertEqual([r.kind for r in found], ["merge"])

    def test_without_enough_groups_to_say_what_is_usual_nothing_is_joined_or_split(self):
        for layout in ({"Alpha": [0] * 8, "Alpha too": [0] * 8},
                       {"Alpha": [0] * 8, "Alpha too": [0] * 8, "Beta": [1] * 8},
                       {"Alpha": [0] * 8, "Alpha too": [0] * 8, "Beta": [1] * 8, "Both": [2] * 5 + [3] * 5}):
            labels, vectors = world(layout)
            found = regroup.analyse(labels, vectors)
            self.assertEqual([r for r in found if r.kind in ("merge", "split")], [], layout)

    def test_unrelated_groups_are_not_joined_however_many(self):
        labels, vectors = world({f"G{k}": [k] * 6 for k in range(DIM)})
        self.assertEqual(regroup.analyse(labels, vectors), [])


class SplitTests(unittest.TestCase):
    MIXED = {**CLEAN, "Both": [5] * 5 + [6] * 6}  # Both is items 40..50: theme 5 is 40..44, theme 6 is 45..50
    LEAVING = [40, 41, 42, 43, 44]

    def test_a_group_of_two_themes_is_split(self):
        labels, vectors = world(self.MIXED)
        found = of_kind(regroup.analyse(labels, vectors), "split")
        self.assertEqual(len(found), 1)
        r = found[0]
        self.assertEqual(r.source, "Both")
        self.assertEqual(r.name, "Both 2")
        self.assertEqual(sorted(r.items), self.LEAVING)  # the smaller theme leaves
        self.assertEqual(r.evidence["stays"], 6)
        self.assertEqual(len(r.evidence["central"]), 3)
        self.assertLessEqual(r.level, 1)

    def test_the_split_is_the_same_at_every_sensitivity_that_reports_it(self):
        labels, vectors = world(self.MIXED)
        for level in (1, regroup.LENIENT):
            found = of_kind(regroup.analyse(labels, vectors, level), "split")
            self.assertEqual([sorted(r.items) for r in found], [self.LEAVING])

    def test_the_proposed_names_are_unique(self):
        labels, vectors = world({**CLEAN, "Both": [5] * 5 + [6] * 6, "Both 2": [7] * 5 + [8] * 6, "Mixed": [9] * 5 + [10] * 6})
        names = [r.name for r in of_kind(regroup.analyse(labels, vectors), "split")]
        self.assertEqual(len(names), 3)
        self.assertEqual(len(set(names)), 3)
        self.assertFalse(set(names) & {"Both", "Both 2", "Mixed"})

    def test_a_coherent_group_is_not_split_however_many_words(self):
        for size in (6, 12, 40):
            for seed in range(4):
                labels, vectors = world({**CLEAN, "Alpha": [0] * size}, seed)
                self.assertEqual(of_kind(regroup.analyse(labels, vectors), "split"), [], f"{size} words, seed {seed}")

    def test_a_group_that_is_too_small_is_not_split(self):
        labels, vectors = world({**CLEAN, "Both": [5] * 3 + [6] * 2})
        self.assertEqual(of_kind(regroup.analyse(labels, vectors), "split"), [])

    def test_parts_smaller_than_the_minimum_do_not_make_a_split(self):
        labels, vectors = world({**CLEAN, "Both": [5] * 8 + [6] * 2})
        found = of_kind(regroup.analyse(labels, vectors), "split")
        self.assertTrue(all(len(r.items) >= regroup.MIN_PART for r in found))

    def test_a_word_going_elsewhere_is_not_also_taken_into_a_split(self):
        labels, vectors = world(self.MIXED)
        vectors[40] = list(vectors[0])  # one of theme 5's words is really about Alpha: it should move, not split away
        found = regroup.analyse(labels, vectors)
        self.assertEqual(moves(found).get(40), ("Both", "Alpha"))
        for r in of_kind(found, "split"):
            self.assertNotIn(40, r.items)

    def test_identical_words_do_not_crash_it(self):
        labels = ["A"] * 8 + ["B"] * 8 + ["C"] * 8 + ["D"] * 8 + ["E"] * 8
        vectors = [[1.0, 0.0, 0.0]] * 40
        regroup.analyse(labels, vectors)  # no exception; what it recommends for a degenerate input is not specified


class RobustnessTests(unittest.TestCase):
    def test_nothing_to_analyse(self):
        self.assertEqual(regroup.analyse([], []), [])
        self.assertEqual(regroup.analyse(["", ""], [[1.0, 0.0], [0.0, 1.0]]), [])

    def test_words_without_a_usable_vector_are_left_out(self):
        labels, vectors = world(CLEAN)
        labels += ["Alpha", "Beta", "Gamma"]
        vectors += [None, [], [0.0] * DIM]
        self.assertEqual(regroup.analyse(labels, vectors), [])

    def test_a_group_with_no_usable_vector_is_not_a_group(self):
        labels, vectors = world(CLEAN)
        labels += ["Ghost"] * 3
        vectors += [None, [], [0.0] * DIM]
        self.assertEqual(regroup.analyse(labels, vectors), [])

    def test_the_vectors_are_not_changed(self):
        labels, vectors = world(CLEAN)
        labels[3] = "Beta"
        before = [list(v) for v in vectors]
        regroup.analyse(labels, vectors)
        self.assertEqual(vectors, before)

    def test_the_answer_does_not_depend_on_the_order_of_the_words(self):
        labels, vectors = world({**CLEAN, "Both": [5] * 5 + [6] * 6, "Alpha too": [0] * 5})
        labels[3] = "Beta"

        def summary(labels, vectors, order):
            found = regroup.analyse([labels[i] for i in order], [vectors[i] for i in order])
            return sorted((r.kind, tuple(sorted(order[i] for i in r.items)), r.source, r.target) for r in found)

        straight = list(range(len(labels)))
        shuffled = straight[:]
        random.Random(4).shuffle(shuffled)
        self.assertEqual(summary(labels, vectors, straight), summary(labels, vectors, shuffled))

    def test_high_dimensional_vectors_of_real_size(self):
        rng = random.Random(3)
        dims = 1024
        centres = [[rng.gauss(0, 1) for _ in range(dims)] for _ in range(5)]
        labels, vectors = [], []
        for k, centre in enumerate(centres):
            for _ in range(10):
                labels.append(f"G{k}")
                vectors.append([c + rng.gauss(0, 0.3) for c in centre])
        labels[0] = "G1"
        found = regroup.analyse(labels, vectors)
        self.assertEqual([(r.kind, r.items, r.target) for r in found], [("move", (0,), "G0")])


def scenario():
    """Every kind of recommendation at once: a misfiled word, an ungrouped one, a theme to split, a group to join."""
    layout = {"Alpha": [0] * 7 + [1], "Beta": [1] * 8, "Gamma": [2] * 5 + [3] * 5, "Delta": [4] * 8,
              "Epsilon": [4] * 5, "Zeta": [5] * 6, "Eta": [6] * 6}
    labels, vectors = world(layout, 5)
    rng = random.Random(11)
    labels.append("")
    vectors.append(point(0, rng))
    words = [f"word{i}" for i in range(len(labels))]
    groups = {name: {"color": palette.oklch_to_hex(0.78, 0.14, 40 * k), "bold": k == 1}
              for k, name in enumerate(layout)}
    entries = [{"word": word, "group": label} for word, label in zip(words, labels)]
    return groups, entries, regroup.analyse(labels, vectors)


class ApplyTests(unittest.TestCase):
    def test_the_scenario_has_every_kind(self):
        _, _, found = scenario()
        self.assertEqual({r.kind for r in found}, {"move", "assign", "split", "merge"})

    def test_applying_all_of_them(self):
        groups, entries, found = scenario()
        new_groups, new_entries, applied = regroup.apply(groups, entries, found)
        self.assertEqual(applied, {"move": 1, "assign": 1, "split": 1, "merge": 1})
        self.assertNotIn("Epsilon", new_groups)  # joined into Delta
        self.assertEqual(new_entries[7]["group"], "Beta")  # the Alpha word that was about Beta
        self.assertEqual(new_entries[-1]["group"], "Alpha")  # the ungrouped one
        self.assertEqual({e["group"] for e in new_entries[26:39]}, {"Delta"})  # Delta and the Epsilon that joined it
        added = set(new_groups) - set(groups)
        self.assertEqual(len(added), 1)
        new = added.pop()
        self.assertEqual(sum(e["group"] == new for e in new_entries), 5)
        self.assertEqual(sum(e["group"] == "Gamma" for e in new_entries), 5)

    def test_the_new_group_gets_a_colour_of_its_own(self):
        groups, entries, found = scenario()
        new_groups, _, _ = regroup.apply(groups, entries, found)
        new = (set(new_groups) - set(groups)).pop()
        colour = new_groups[new]["color"]
        self.assertRegex(colour, r"^#[0-9a-f]{6}$")
        self.assertNotIn(colour, [g["color"] for name, g in new_groups.items() if name != new])
        self.assertFalse(new_groups[new]["bold"])

    def test_the_inputs_are_not_changed(self):
        groups, entries, found = scenario()
        before = (repr(groups), repr(entries))
        regroup.apply(groups, entries, found)
        self.assertEqual((repr(groups), repr(entries)), before)

    def test_applying_twice_changes_nothing_more(self):
        groups, entries, found = scenario()
        once = regroup.apply(groups, entries, found)
        again = regroup.apply(once[0], once[1], found)
        self.assertEqual(again[:2], once[:2])
        self.assertEqual(again[2], {})

    def test_every_subset_applies_cleanly(self):
        groups, entries, found = scenario()
        found = found[:10]
        for size in range(len(found) + 1):
            for subset in itertools.combinations(found, size):
                new_groups, new_entries, applied = regroup.apply(groups, entries, list(subset))
                self.assertEqual([e["word"] for e in new_entries], [e["word"] for e in entries])
                for e in new_entries:
                    self.assertTrue(e["group"] == "" or e["group"] in new_groups, (subset, e))
                for value in new_groups.values():
                    self.assertEqual(set(value), {"color", "bold"})
                self.assertLessEqual(sum(applied.values()), len(subset))

    def test_the_order_of_the_chosen_ones_does_not_matter(self):
        groups, entries, found = scenario()
        reference = regroup.apply(groups, entries, found)
        for seed in range(5):
            shuffled = found[:]
            random.Random(seed).shuffle(shuffled)
            self.assertEqual(regroup.apply(groups, entries, shuffled), reference)

    def test_a_chain_of_joins_ends_in_the_last_group(self):
        groups = {n: {"color": "#112233", "bold": False} for n in "ABC"}
        entries = [{"word": w, "group": g} for w, g in (("a", "A"), ("b", "B"), ("c", "C"))]
        found = [regroup.Recommendation("merge", 0, 1.0, (), "A", "B", ), regroup.Recommendation("merge", 0, 1.0, (), "B", "C")]
        new_groups, new_entries, applied = regroup.apply(groups, entries, found)
        self.assertEqual(list(new_groups), ["C"])
        self.assertEqual({e["group"] for e in new_entries}, {"C"})
        self.assertEqual(applied, {"merge": 2})

    def test_a_join_that_became_a_loop_is_skipped(self):
        groups = {n: {"color": "#112233", "bold": False} for n in "AB"}
        entries = [{"word": "a", "group": "A"}, {"word": "b", "group": "B"}]
        found = [regroup.Recommendation("merge", 0, 1.0, (), "A", "B"), regroup.Recommendation("merge", 0, 1.0, (), "B", "A")]
        new_groups, new_entries, applied = regroup.apply(groups, entries, found)
        self.assertEqual(list(new_groups), ["B"])
        self.assertEqual({e["group"] for e in new_entries}, {"B"})
        self.assertEqual(applied, {"merge": 1})

    def test_a_move_whose_word_is_not_where_it_was_is_skipped(self):
        groups = {n: {"color": "#112233", "bold": False} for n in "AB"}
        entries = [{"word": "a", "group": "B"}]
        found = [regroup.Recommendation("move", 0, 1.0, (0,), "A", "B")]
        self.assertEqual(regroup.apply(groups, entries, found)[2], {})

    def test_a_move_to_a_group_that_is_gone_is_skipped(self):
        groups = {"A": {"color": "#112233", "bold": False}}
        entries = [{"word": "a", "group": "A"}]
        found = [regroup.Recommendation("move", 0, 1.0, (0,), "A", "Gone"), regroup.Recommendation("move", 0, 1.0, (7,), "A", "A")]
        _, new_entries, applied = regroup.apply(groups, entries, found)
        self.assertEqual((new_entries, applied), (entries, {}))

    def test_an_assignment_does_not_overwrite_a_word_that_has_a_group_now(self):
        groups = {n: {"color": "#112233", "bold": False} for n in "AB"}
        entries = [{"word": "a", "group": "B"}]
        found = [regroup.Recommendation("assign", 0, 1.0, (0,), "", "A")]
        self.assertEqual(regroup.apply(groups, entries, found)[1], entries)

    def test_an_assignment_to_a_word_whose_group_was_deleted_goes_through(self):
        groups = {"A": {"color": "#112233", "bold": False}}
        entries = [{"word": "a", "group": "Deleted"}]
        found = [regroup.Recommendation("assign", 0, 1.0, (0,), "", "A")]
        self.assertEqual(regroup.apply(groups, entries, found)[1], [{"word": "a", "group": "A"}])

    def test_the_new_group_name_is_unique_and_may_have_been_edited(self):
        groups = {"Fruit": {"color": "#112233", "bold": False}, "Fruit 2": {"color": "#332211", "bold": True}}
        entries = [{"word": "a", "group": "Fruit"}, {"word": "b", "group": "Fruit"}]
        found = [regroup.Recommendation("split", 0, 1.0, (0, 1), "Fruit", name="  Fruit ")]
        new_groups, new_entries, applied = regroup.apply(groups, entries, found)
        self.assertEqual({e["group"] for e in new_entries}, {"Fruit 3"})
        self.assertIn("Fruit 3", new_groups)
        self.assertEqual(applied, {"split": 1})

    def test_groups_given_as_plain_colours_are_accepted(self):
        found = [regroup.Recommendation("split", 0, 1.0, (0,), "A", name="B")]
        new_groups, _, _ = regroup.apply({"A": "#aabbcc"}, [{"word": "a", "group": "A"}], found)
        self.assertEqual(new_groups["A"], {"color": "#aabbcc", "bold": False})
        self.assertRegex(new_groups["B"]["color"], r"^#[0-9a-f]{6}$")

    def test_nothing_chosen_nothing_changes(self):
        groups, entries, _ = scenario()
        self.assertEqual(regroup.apply(groups, entries, []), (groups, entries, {}))


class UniqueNameTests(unittest.TestCase):
    def test_free_names_stay(self):
        self.assertEqual(regroup.unique_name("Fruit", {"Veg"}), "Fruit")

    def test_taken_names_get_a_number(self):
        self.assertEqual(regroup.unique_name("Fruit", {"Fruit"}), "Fruit 2")
        self.assertEqual(regroup.unique_name("Fruit", {"Fruit", "Fruit 2"}), "Fruit 3")

    def test_blank_names_and_spaces(self):
        self.assertEqual(regroup.unique_name("", set()), "New group")
        self.assertEqual(regroup.unique_name("   ", {"New group"}), "New group 2")
        self.assertEqual(regroup.unique_name("a   b", set()), "a b")
        self.assertTrue(re.match(r"^New group", regroup.unique_name(None, set())))


def identity(r):
    """What makes two recommendations the same suggestion: a merge is the pair, whichever way round it joins."""
    if r.kind == "merge":
        return ("merge", tuple(sorted((r.source, r.target))))
    return (r.kind, r.source, r.target, tuple(sorted(r.items)))


class LevelConsistencyTests(unittest.TestCase):
    """The dialog analyses once, at the most lenient level, and filters by `level`: what it shows at "likely" must be
    what analysing at "likely" says, or the sensitivity setting would change the answers and not just their number."""

    def assertConsistent(self, labels, vectors):
        everything = regroup.analyse(labels, vectors, regroup.LENIENT)
        for level in range(regroup.LENIENT):
            wanted = sorted(identity(r) for r in everything if r.level <= level)
            self.assertEqual(sorted(identity(r) for r in regroup.analyse(labels, vectors, level)), wanted,
                             f"at level {level}")

    def test_a_demo_world_where_a_borderline_move_would_hide_a_split(self):
        # "horse" is a borderline move out of Mixed (a mixed group has no centre); taking it out at that level used to
        # leave Mixed with parts of 4 and 2 words, and so no split at any level.
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
        try:
            import fake_embeddings
        finally:
            sys.path.pop(0)
        groups, entries = fake_embeddings.reorganize_world()
        labels = [entry["group"] if entry["group"] in groups else "" for entry in entries]
        vectors = [fake_embeddings.vector_for(entry["word"]) for entry in entries]
        found = regroup.analyse(labels, vectors, regroup.LENIENT)
        splits = of_kind(found, "split")
        self.assertEqual([(r.source, sorted(entries[i]["word"] for i in r.items)) for r in splits],
                         [("Mixed", ["cat", "dog", "horse"])])
        self.assertLessEqual(splits[0].level, 1)
        self.assertConsistent(labels, vectors)

    def test_the_levels_agree_on_random_untidy_worlds(self):
        for seed in range(6):
            rng = random.Random(seed)
            labels, vectors = world({**CLEAN, "Both": [5] * 5 + [6] * 6, "Twin": [0] * 6}, seed)
            for item in rng.sample(range(len(labels)), 6):  # misfile a few words
                labels[item] = rng.choice(sorted(set(labels)))
            labels += [""] * 3
            vectors += [point(rng.randrange(DIM), rng) for _ in range(3)]
            self.assertConsistent(labels, vectors)


class DescribeTests(unittest.TestCase):
    WORDS = ["migraine", "Paris", "Rome", "Oslo", "fever", "cough", "flu", "rash"]

    def test_a_move_names_the_word_the_groups_and_the_neighbours(self):
        r = regroup.Recommendation("move", 0, 0.5, (0,), "Cities", "Health",
                                   evidence={"near_target": [4, 5, 6], "near_source": [1, 2]})
        what, why = regroup.describe(r, self.WORDS)
        self.assertEqual(what, "Move “migraine” from Cities to Health")
        self.assertEqual(why, "Reads like “fever”, “cough”, “flu” in Health more than like “Paris”, “Rome” in Cities.")

    def test_a_placement_has_no_source(self):
        r = regroup.Recommendation("assign", 1, 0.5, (0,), "", "Health", evidence={"near_target": [4], "near_source": []})
        what, why = regroup.describe(r, self.WORDS)
        self.assertEqual(what, "Put “migraine” in Health")
        self.assertEqual(why, "Reads like “fever” in Health.")

    def test_a_merge_gives_the_ratio_and_examples(self):
        r = regroup.Recommendation("merge", 1, -0.5, (), "Towns", "Cities", evidence={"ratio": 0.5, "examples": [1, 2]})
        what, why = regroup.describe(r, self.WORDS)
        self.assertEqual(what, "Join Towns into Cities")
        self.assertIn("50%", why)
        self.assertIn("“Paris”, “Rome” from Towns would sit well in Cities", why)

    def test_a_split_counts_the_words_that_leave_and_stay(self):
        r = regroup.Recommendation("split", 1, 1.2, (0, 1, 2, 3, 4), "Mixed", "", "Mixed 2",
                                   evidence={"central": [1, 2, 3], "stays": 6})
        what, why = regroup.describe(r, self.WORDS)
        self.assertEqual(what, "Split 5 words off Mixed into a new group")
        self.assertEqual(why, "“Paris”, “Rome”, “Oslo” and 2 more resemble each other and not the 6 words that stay "
                              "in Mixed.")

    def test_a_split_that_quotes_every_word_does_not_count_zero_more(self):
        r = regroup.Recommendation("split", 1, 1.2, (1, 2, 3), "Mixed", "", "Mixed 2",
                                   evidence={"central": [1, 2, 3], "stays": 4})
        what, why = regroup.describe(r, self.WORDS)
        self.assertEqual(what, "Split 3 words off Mixed into a new group")
        self.assertEqual(why, "“Paris”, “Rome”, “Oslo” resemble each other and not the 4 words that stay in Mixed.")

    def test_missing_evidence_still_reads(self):
        for kind in ("move", "assign", "merge", "split"):
            r = regroup.Recommendation(kind, 0, 0.1, (0,), "A", "B")
            what, why = regroup.describe(r, self.WORDS)
            self.assertTrue(what and isinstance(why, str))

    def test_every_recommendation_of_a_real_analysis_can_be_described(self):
        rng = random.Random(3)
        labels, vectors = [], []
        for name, axis in (("Alpha", 0), ("Beta", 1), ("Gamma", 2), ("Delta", 3), ("Epsilon", 4)):
            for _ in range(8):
                labels.append(name)
                vectors.append(point(axis, rng))
        labels[0] = "Beta"  # a word of Alpha filed under Beta
        labels += [""]
        vectors += [point(2, rng)]
        words = [f"w{i}" for i in range(len(labels))]
        found = regroup.analyse(labels, vectors)
        self.assertTrue(found)
        for r in found:
            what, why = regroup.describe(r, words)
            self.assertTrue(what and why)


if __name__ == "__main__":
    unittest.main()
