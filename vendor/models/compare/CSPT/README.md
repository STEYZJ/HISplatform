# CSPT / CP-Transformer Paper-Derived Reproduction Baseline

This directory contains a paper-derived PyTorch reproduction of
**Concern With Center-Pixel Labeling: Center-Specific Perception Transformer
Network for Hyperspectral Image Classification**.

The paper states that source code will be released at
`https://github.com/Chirsycy/CP-Transformer`, but that repository was not
publicly accessible when this reproduction was planned/audited (2026-05-31 /
2026-10-26). This implementation follows the paper text and figures, with
conservative defaults for details that are not specified in the manuscript.

Use this implementation in comparison tables as
`CSPT (paper-derived reproduction baseline)`, not as the official
CP-Transformer result.

> **2026-10-26 code fix — old numbers are invalid.** The audit found that the
> stage composition did not follow Fig. 2 (missing post-CFA LayerNorm and two
> Add&Norm blocks) and that the training/evaluation protocol had several
> reproducibility defects. The code below is the fixed version. Any CSPT
> result produced before this fix (saved under `result/`) was produced by the
> old, non-faithful architecture and/or a different protocol; do not mix those
> numbers with the new ones. The original code is backed up at
> `/data2/lzj/lab/对比模型/CSPT_backup_20261026_before_fix`.

## What was fixed (2026-10-26)

1. **Architecture fidelity (Fig. 2).** Each stage is now
   `CFA -> LayerNorm -> SSFA -> Add&Norm -> HIN -> Add&Norm`
   (`cspt/model.py`: `post_cfa_norm`, `add_norm_ssfa`, `add_norm_hin`, `AddNorm`).
   The previous code only had `CFA -> SSFA -> HIN`.
2. **Data split protocol follows the Mamba_test main model.** The split
   construction is unchanged (shared `common_hsi` `reference_protocol`, same
   per-class train/val/test counts as the manuscript). Only the seed policy was
   aligned: for every repetition a **fresh random split seed** is drawn and
   recorded (`--split-seed-mode random`, like the main pipeline's
   `--split-seed-mode random`), while the model initialisation seed is
   **fixed** (`--model-seed`, default 49, like the main pipeline's
   `DEFAULT_SEED`). Previously one seed controlled both split and init.
3. **Checkpoint selection matches the main model's val/final protocols.**
   `--selection-mode auto`: best epoch on the validation split when the
   protocol defines one (Botswana/KSC/WHU-Hi-LongKou); final epoch when it does
   not (PaviaU reference protocol has `val=0`). The previous code silently used
   the **training set** as validation for PaviaU, i.e. selected checkpoints on
   training accuracy.
4. **Evaluation batch = training batch (paper: 200).** SSFA computes attention
   across the batch dimension (paper Eq. 8, "b denotes the batch number"), so
   predictions and OA depend on the evaluation batch size. Keep
   `--eval-batch-size` equal to `--batch-size`; do not compare numbers obtained
   with different evaluation batch sizes.
5. **Metrics.** AA now averages per-class recall over classes with non-zero
   support (like `sklearn.balanced_accuracy_score` / the main model); the
   confusion matrix raises on out-of-range labels instead of silently dropping
   them; per-class `support` is recorded.
6. **Traceability.** Every run records `split_seed`, `split_seed_mode`,
   `model_seed`, `selection_mode`, `eval_batch_size` and a SHA-256
   `split_fingerprint` (train/val/test coordinates+labels) in `summary.json`;
   `aggregate.json` records the same protocol fields. `--save-split` also
   writes `split.npz`. A previous `config.json` is preserved as
   `config.json.prevNN` instead of being silently overwritten. A recorded
   split can be replayed with
   `--split-seed-mode fixed --split-seed <recorded split_seed>`.
7. **Guards.** Non-contiguous GT labels now raise (instead of silently
   mis-shifting class ids), invalid `--runs/--epochs/--batch-size` raise, and
   `--no-train-as-val` is a deprecated no-op (validation fallback is off by
   default; `--allow-train-as-val` exists for debugging only).

## Assumptions

- Input patches are channel-first tensors: `B x bands x patch x patch`.
- The channel schedule follows Fig. 2: `B/2 -> B/4 -> B/6 -> B/8 -> 16`.
- The paper protocol uses `15x15` samples, Adam, `lr=1e-4`,
  `weight_decay=1e-6`, dropout `0.3`, and batch size `200`; these are the
  defaults here.
- Paper protocol splits use 20 labeled pixels per class for training, 5% per
  class for validation, and the remaining labeled pixels for testing. The
  paper's Table I "Test" column appears to count *all* labeled pixels, so the
  paper's reported ~99% is **not directly comparable** to this clean
  (disjoint) protocol; the clean split is a deliberate reproduction
  assumption, not the paper's literal protocol.
- The default unified protocol uses the shared `common_hsi` splits
  (`reference_protocol`, the same partition counts as the Mamba_test main
  model) and `13x13` patches.
- Transposed convolutions use stride 1 and padding that preserves spatial size.
- CFA uses PyTorch's standard Softsign implementation for the paper's Softsign
  activation, whose equation is ambiguously typeset in the PDF.
- Details not specified in the paper are conservative reproduction
  assumptions: `ChannelProjection = ConvTrans2d(1x1)+BN+GELU` between stages,
  group-transposed convolution with the largest divisor <= 8 groups,
  `MaxPool2d(3,1,1)` in the IPE, and a 1-D transposed convolution with a single
  channel for `v_ssfa`.
- Paper Table VII (Param/FLOPs) cannot be reconciled with the described
  architecture or with the reproduced parameter counts (e.g. it reports the
  same 0.33M parameters for 200-band and 144-band inputs), so it is not used as
  a fidelity target.

## Unified comparison mode (4 datasets, split follows Mamba_test)

```bash
# GPU 0: Botswana + PaviaU + KSC ; GPU 1: WHU-Hi-LongKou (or run on one GPU)
tmux new-session -d -s cspt_u13_g0 '
  source /home/lzj/miniconda3/etc/profile.d/conda.sh &&
  conda activate Mamba_test &&
  cd /data2/lzj/lab/对比模型/CSPT &&
  RUN_ID=cspt_unified_patch13_fixed_mamba_protocol_g0 \
  CUDA_VISIBLE_DEVICES_CSPT=0 \
    bash scripts/run_cspt_unified_patch13_gpu0.sh Botswana PaviaU KSC
'

tmux new-session -d -s cspt_u13_g1 '
  source /home/lzj/miniconda3/etc/profile.d/conda.sh &&
  conda activate Mamba_test &&
  cd /data2/lzj/lab/对比模型/CSPT &&
  RUN_ID=cspt_unified_patch13_fixed_mamba_protocol_g0 \
  CUDA_VISIBLE_DEVICES_CSPT=1 \
    bash scripts/run_cspt_unified_patch13_gpu0.sh WHU-Hi-LongKou
'
```

Default protocol for this mode: `reference_protocol` split (Mamba_test
counts), 13x13 patches, 500 epochs, dihedral-8 augmentation, 10 repetitions,
model seed 49 fixed, random split seed per repetition, eval batch 200.

For a single run without augmentation (diagnostics only):

```bash
cd /data2/lzj/lab/对比模型/CSPT
python train.py --protocol unified --dataset Botswana \
  --split-mode reference_protocol --patch-size 13 --epochs 50 --runs 1 \
  --seed 49 --model-seed 49 --split-seed-mode random --selection-mode auto \
  --batch-size 200 --eval-batch-size 200
```

## Paper protocol mode

```bash
cd /data2/lzj/lab/对比模型/CSPT
RUN_ID=cspt_paper_protocol_fixed_20261026 EPOCHS_CSPT_PAPER=200 RUNS_CSPT_PAPER=10 \
  bash scripts/run_cspt_paper_protocol.sh
```

The script defaults to `Indian_pines`, `Houston`, `KSC`, and `Botswana`.
Pass dataset names as positional arguments to run a subset.

## Patch-13 Botswana/KSC comparison mode (paper protocol)

```bash
RUN_ID=cspt_botswana_ksc_patch13_fixed_20261026 \
  bash scripts/run_cspt_botswana_ksc_patch13_gpu0.sh Botswana KSC
```

## Replaying an exact split

`summary.json` records `split_seed` and `model_seed`. To replay a run exactly:

```bash
python train.py --protocol unified --dataset Botswana \
  --split-mode reference_protocol --patch-size 13 --runs 1 \
  --model-seed <recorded model_seed> \
  --split-seed-mode fixed --split-seed <recorded split_seed> \
  --selection-mode auto --batch-size 200 --eval-batch-size 200
```

## Smoke test

```bash
cd /data2/lzj/lab/对比模型/CSPT
PYTHONPATH=/data2/lzj/lab/对比模型 /home/lzj/miniconda3/envs/Mamba_test/bin/python \
  -m unittest discover -s tests -v
```

The 27 unit tests cover the Fig. 2 stage composition/wiring, channel schedule,
forward shapes, SSFA/HIN identities, split randomness/fingerprints,
validation-fallback behaviour, metrics (OA/AA/Kappa/support), and the
seed/selection protocol helpers.
