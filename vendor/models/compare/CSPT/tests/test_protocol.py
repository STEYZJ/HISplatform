import argparse
import unittest

import train


def make_args(**overrides):
    values = dict(
        seed=49,
        model_seed=None,
        split_seed_mode="random",
        split_seed=None,
        selection_mode="auto",
        batch_size=200,
        eval_batch_size=None,
        runs=10,
        epochs=500,
    )
    values.update(overrides)
    return argparse.Namespace(**values)


class CSPTProtocolTest(unittest.TestCase):
    def test_model_seed_is_fixed_and_independent_of_run_index(self):
        args = make_args(seed=49)
        self.assertEqual(train.resolve_model_seed(args), 49)
        args = make_args(seed=49, model_seed=7)
        self.assertEqual(train.resolve_model_seed(args), 7)

    def test_random_split_seed_draws_fresh_entropy_per_run(self):
        args = make_args(split_seed_mode="random")
        seeds = {train.resolve_split_seed(args, run_index) for run_index in range(8)}
        self.assertEqual(len(seeds), 8)
        self.assertTrue(all(isinstance(seed, int) and seed >= 0 for seed in seeds))

    def test_seed_split_mode_is_reproducible(self):
        args = make_args(split_seed_mode="seed", seed=49)
        self.assertEqual(train.resolve_split_seed(args, 0), 49)
        self.assertEqual(train.resolve_split_seed(args, 3), 52)
        args = make_args(split_seed_mode="seed", seed=49, split_seed=1000)
        self.assertEqual(train.resolve_split_seed(args, 2), 1002)

    def test_fixed_split_mode_replays_same_split(self):
        args = make_args(split_seed_mode="fixed", seed=49)
        self.assertEqual({train.resolve_split_seed(args, index) for index in range(5)}, {49})
        args = make_args(split_seed_mode="fixed", split_seed=123456)
        self.assertEqual(train.resolve_split_seed(args, 4), 123456)

    def test_selection_mode_auto_matches_main_model_protocols(self):
        # Botswana/KSC/LongKou have a validation split -> val selection.
        self.assertEqual(train.resolve_selection_mode("auto", True), "val")
        # PaviaU reference protocol has val=0 -> final-epoch evaluation.
        self.assertEqual(train.resolve_selection_mode("auto", False), "final")
        self.assertEqual(train.resolve_selection_mode("final", True), "final")
        self.assertEqual(train.resolve_selection_mode("val", True), "val")
        with self.assertRaises(ValueError):
            train.resolve_selection_mode("val", False)
        with self.assertRaises(ValueError):
            train.resolve_selection_mode("bogus", True)

    def test_parser_defaults_follow_mamba_test_convention(self):
        parser = train.build_parser()
        args = parser.parse_args(["--dataset", "Botswana"])
        self.assertEqual(args.split_seed_mode, "random")
        self.assertEqual(args.selection_mode, "auto")
        self.assertIsNone(args.model_seed)
        self.assertIsNone(args.eval_batch_size)
        self.assertEqual(args.seed, 49)
        self.assertEqual(args.batch_size, 200)
        self.assertFalse(args.allow_train_as_val)


if __name__ == "__main__":
    unittest.main()
