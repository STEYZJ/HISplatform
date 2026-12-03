"""Model tests: reproduces the architecture described in Fig. 2/3/5 and Eqs. (1)-(12)."""

import os
import sys
import unittest

import numpy as np
import torch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cspt2.model import (  # noqa: E402
    AddNorm,
    CPTransformer,
    CPTransformerStage,
    CentralPixelFocusAttention,
    HierarchicalIntegrationBlock,
    HierarchicalIntegrationNetwork,
    LayerNorm2d,
    SpectralSaliencyFocusAttention,
    _largest_divisor_at_most,
    count_parameters,
    default_stage_channels,
)


class TestStageChannels(unittest.TestCase):
    def test_figure2_schedule(self):
        self.assertEqual(default_stage_channels(145), [72, 36, 24, 18])
        self.assertEqual(default_stage_channels(270), [135, 67, 45, 33])
        self.assertEqual(default_stage_channels(176), [88, 44, 29, 22])
        self.assertEqual(default_stage_channels(103), [51, 25, 17, 12])

    def test_group_count(self):
        self.assertEqual(_largest_divisor_at_most(72, 8), 8)
        self.assertEqual(_largest_divisor_at_most(67, 8), 1)
        self.assertEqual(_largest_divisor_at_most(44, 8), 4)
        self.assertEqual(_largest_divisor_at_most(17, 8), 1)


class TestLayerNorm2d(unittest.TestCase):
    def test_normalises_each_spatial_token(self):
        torch.manual_seed(0)
        layer = LayerNorm2d(16)
        tokens = torch.randn(2, 16, 5, 5)
        out = layer(tokens)
        self.assertEqual(tuple(out.shape), (2, 16, 5, 5))
        means = out.mean(dim=1)
        variances = out.var(dim=1, unbiased=False)
        self.assertTrue(torch.allclose(means, torch.zeros_like(means), atol=1e-5))
        self.assertTrue(torch.allclose(variances, torch.ones_like(variances), atol=1e-4))


class TestCFA(unittest.TestCase):
    def test_equations(self):
        torch.manual_seed(0)
        channels = 12
        cfa = CentralPixelFocusAttention(channels, dropout=0.0).eval()
        x = torch.randn(2, channels, 5, 5)
        with torch.no_grad():
            out = cfa(x)

            z = cfa.norm(x)
            local = cfa.local(z)
            k = torch.nn.functional.normalize(cfa.key_proj(z), p=2, dim=1)
            q = k[:, :, 2, 2].unsqueeze(-1).unsqueeze(-1)
            similarity = (k * q).sum(dim=1, keepdim=True)
            attended = torch.nn.functional.softsign(similarity) * cfa.value_proj(z)
            expected = attended + local

        self.assertEqual(tuple(out.shape), (2, channels, 5, 5))
        self.assertTrue(torch.allclose(out, expected, atol=1e-6))

    def test_center_is_query(self):
        torch.manual_seed(1)
        channels = 8
        cfa = CentralPixelFocusAttention(channels, dropout=0.0).eval()
        x = torch.randn(1, channels, 3, 3)
        with torch.no_grad():
            z = cfa.norm(x)
            k = torch.nn.functional.normalize(cfa.key_proj(z), p=2, dim=1)
            norm = k.norm(dim=1)
        self.assertTrue(torch.allclose(norm, torch.ones_like(norm), atol=1e-5))


class TestSSFA(unittest.TestCase):
    def test_equation_and_batch_coupling(self):
        torch.manual_seed(0)
        channels = 16
        ssfa = SpectralSaliencyFocusAttention(channels).eval()
        x = torch.randn(4, channels, 5, 5)
        with torch.no_grad():
            out = ssfa(x)

            features = ssfa.gap(x).flatten(1)
            z = ssfa.norm(features)
            qk = torch.matmul(z, z.t())
            kk = (z * z).sum(dim=1)
            r = qk / (kk.unsqueeze(0) + ssfa.eps)
            v = ssfa.value_proj(features.unsqueeze(-1)).squeeze(-1)
            w = torch.softmax(r, dim=-1) @ v
            expected = x + x * w.unsqueeze(-1).unsqueeze(-1)

            alone = ssfa(x[:1])

        self.assertEqual(tuple(out.shape), (4, channels, 5, 5))
        self.assertTrue(torch.allclose(out, expected, atol=1e-6))
        # Eq. (8): attention is computed across the batch dimension, so a
        # sample's output changes with the other samples in its batch.
        self.assertFalse(torch.allclose(out[:1], alone, atol=1e-6))

    def test_batch_permutation_equivariance(self):
        torch.manual_seed(0)
        ssfa = SpectralSaliencyFocusAttention(8).eval()
        x = torch.randn(6, 8, 3, 3)
        order = torch.tensor([4, 1, 5, 0, 3, 2])
        with torch.no_grad():
            plain = ssfa(x)
            permuted = ssfa(x[order])
        self.assertTrue(torch.allclose(permuted, plain[order], atol=1e-6))


class TestHIN(unittest.TestCase):
    def test_three_blocks_and_residual(self):
        torch.manual_seed(0)
        channels = 8
        hin = HierarchicalIntegrationNetwork(channels, dropout=0.0).eval()
        self.assertEqual(len(hin.blocks), 3)
        x = torch.randn(2, channels, 5, 5)
        with torch.no_grad():
            out = hin(x)
            x_in = hin.norm_in(x)
            h = x_in
            for block in hin.blocks:
                h = block(h)
            expected = h + x_in
        self.assertTrue(torch.allclose(out, expected, atol=1e-6))

    def test_hib_order(self):
        hib = HierarchicalIntegrationBlock(8)
        # LayerNorm(Gelu(ConvTrans(x))) per Eq. (11)
        names = [name for name, _ in hib.named_children()]
        self.assertEqual(names, ["conv", "act", "norm"])

    def test_hib_keeps_spatial_size(self):
        hib = HierarchicalIntegrationBlock(16).eval()
        self.assertEqual(hib.conv.kernel_size, (3, 3))
        with torch.no_grad():
            out = hib(torch.randn(2, 16, 13, 13))
        self.assertEqual(tuple(out.shape), (2, 16, 13, 13))


class TestAddNorm(unittest.TestCase):
    def test_add_then_norm(self):
        torch.manual_seed(0)
        layer = AddNorm(8)
        residual = torch.randn(2, 8, 4, 4)
        update = torch.randn(2, 8, 4, 4)
        out = layer(residual, update)
        expected = layer.norm(residual + update)
        self.assertTrue(torch.allclose(out, expected, atol=1e-6))


class TestFullModel(unittest.TestCase):
    def test_stage_composition(self):
        model = CPTransformer(in_bands=145, num_classes=14, patch_size=13)
        stage = model.stages[0]
        self.assertIsInstance(stage, CPTransformerStage)
        names = [name for name, _ in stage.named_children()]
        self.assertEqual(
            names,
            ["cfa", "post_cfa_norm", "ssfa", "add_norm_ssfa", "hin", "add_norm_hin"],
        )
        self.assertEqual(len(model.stages), 4)
        self.assertEqual(len(model.projections), 4)

    def test_forward_call_order(self):
        model = CPTransformer(in_bands=64, num_classes=4).eval()
        stage = model.stages[0]
        order = []
        targets = {
            "cfa": stage.cfa,
            "post_cfa_norm": stage.post_cfa_norm,
            "ssfa": stage.ssfa,
            "add_norm_ssfa": stage.add_norm_ssfa,
            "hin": stage.hin,
            "add_norm_hin": stage.add_norm_hin,
        }
        handles = [
            module.register_forward_hook(
                lambda _m, _i, _o, key=key: order.append(key)
            )
            for key, module in targets.items()
        ]
        with torch.no_grad():
            model(torch.randn(2, 64, 13, 13))
        for handle in handles:
            handle.remove()
        self.assertEqual(
            order,
            ["cfa", "post_cfa_norm", "ssfa", "add_norm_ssfa", "hin", "add_norm_hin"],
        )

    def test_forward_shapes_for_all_datasets(self):
        for bands, classes in ((145, 14), (103, 9), (176, 13), (270, 9)):
            model = CPTransformer(in_bands=bands, num_classes=classes).eval()
            with torch.no_grad():
                logits = model(torch.randn(3, bands, 13, 13))
            self.assertEqual(tuple(logits.shape), (3, classes))
            self.assertGreater(count_parameters(model), 0)

    def test_backward(self):
        model = CPTransformer(in_bands=32, num_classes=5)
        logits = model(torch.randn(4, 32, 13, 13))
        loss = logits.mean()
        loss.backward()
        grads = [p.grad for p in model.parameters() if p.requires_grad and p.grad is not None]
        self.assertTrue(grads)
        self.assertTrue(all(torch.isfinite(g).all() for g in grads))

    def test_rejects_bad_input_rank(self):
        model = CPTransformer(in_bands=8, num_classes=2)
        with self.assertRaises(ValueError):
            model(torch.randn(2, 8, 13))


if __name__ == "__main__":
    unittest.main()
