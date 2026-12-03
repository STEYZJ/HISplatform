import unittest

import torch
import torch.nn as nn

from cspt.model import (
    AddNorm,
    CPTransformer,
    CentralPixelFocusAttention,
    ChannelLayerNorm,
    HierarchicalIntegrationNetwork,
    SpectralSaliencyFocusAttention,
    build_channel_schedule,
    count_parameters,
)


class CPTransformerModelTest(unittest.TestCase):
    def test_channel_schedule_follows_paper_ratios_and_final_width(self):
        self.assertEqual(build_channel_schedule(145), [72, 36, 24, 18, 16])
        self.assertEqual(build_channel_schedule(200), [100, 50, 33, 25, 16])

    def test_forward_returns_class_logits_for_patch_13_and_15(self):
        for patch_size in (13, 15):
            model = CPTransformer(in_channels=103, num_classes=9, dropout=0.0)
            model.eval()
            inputs = torch.randn(2, 103, patch_size, patch_size)
            with torch.no_grad():
                logits = model(inputs)
            self.assertEqual(tuple(logits.shape), (2, 9))
            self.assertGreater(count_parameters(model), 0)

    def test_stage_composition_matches_paper_fig2(self):
        """Paper Fig. 2: CFA -> LayerNorm -> SSFA -> Add&Norm -> HIN -> Add&Norm."""
        model = CPTransformer(in_channels=103, num_classes=9, dropout=0.0)
        for stage in model.stages:
            self.assertIsInstance(stage.cfa, CentralPixelFocusAttention)
            self.assertIsInstance(stage.post_cfa_norm, ChannelLayerNorm)
            self.assertIsInstance(stage.ssfa, SpectralSaliencyFocusAttention)
            self.assertIsInstance(stage.add_norm_ssfa, AddNorm)
            self.assertIsInstance(stage.hin, HierarchicalIntegrationNetwork)
            self.assertIsInstance(stage.add_norm_hin, AddNorm)

    def test_stage_module_call_order_matches_paper_fig2(self):
        """Forward call order must be CFA -> LN -> SSFA -> Add&Norm -> HIN -> Add&Norm."""
        model = CPTransformer(in_channels=103, num_classes=9, dropout=0.0)
        model.eval()
        stage = model.stages[0]
        order = []
        handles = []
        for name in ("cfa", "post_cfa_norm", "ssfa", "add_norm_ssfa", "hin", "add_norm_hin"):
            module = getattr(stage, name)
            handles.append(module.register_forward_hook(lambda m, i, o, n=name: order.append(n)))
        try:
            with torch.no_grad():
                stage(torch.randn(2, model.channel_schedule[0], 13, 13))
        finally:
            for handle in handles:
                handle.remove()
        self.assertEqual(order, ["cfa", "post_cfa_norm", "ssfa", "add_norm_ssfa", "hin", "add_norm_hin"])

    def test_add_norm_is_residual_then_channel_layernorm(self):
        add_norm = AddNorm(channels=6)
        residual = torch.randn(2, 6, 5, 5)
        delta = torch.randn(2, 6, 5, 5)
        expected = add_norm.norm(residual + delta)
        self.assertTrue(torch.allclose(add_norm(residual, delta), expected))


    def test_ssfa_zero_value_projection_returns_input(self):
        module = SpectralSaliencyFocusAttention(channels=6)
        module.eval()
        with torch.no_grad():
            module.value.weight.zero_()
        inputs = torch.randn(3, 6, 5, 5)
        with torch.no_grad():
            outputs = module(inputs)
        self.assertTrue(torch.allclose(outputs, inputs, atol=1e-6))

    def test_hin_zero_convolutions_return_normalized_input(self):
        module = HierarchicalIntegrationNetwork(channels=6, dropout=0.0)
        module.eval()
        with torch.no_grad():
            for block in module.blocks:
                block.conv.weight.zero_()
        inputs = torch.randn(2, 6, 5, 5)
        with torch.no_grad():
            expected = module.input_norm(inputs)
            outputs = module(inputs)
        self.assertTrue(torch.allclose(outputs, expected, atol=1e-6))

    def test_paper_dropout_is_elementwise_not_channelwise(self):
        cfa = CentralPixelFocusAttention(channels=6, dropout=0.3)
        hin = HierarchicalIntegrationNetwork(channels=6, dropout=0.3)
        self.assertIsInstance(cfa.dropout, nn.Dropout)
        self.assertNotIsInstance(cfa.dropout, nn.Dropout2d)
        self.assertIsInstance(hin.dropout, nn.Dropout)
        self.assertNotIsInstance(hin.dropout, nn.Dropout2d)


if __name__ == "__main__":
    unittest.main()
