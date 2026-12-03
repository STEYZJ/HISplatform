import torch
from torch import nn
from torch.nn import functional as F
from einops.layers.torch import Reduce
from itertools import repeat
import collections.abc
try:
    from thop import profile
except ImportError:
    profile = None


def _ntuple(n):
    def parse(x):
        if isinstance(x, collections.abc.Iterable):
            return x
        return tuple(repeat(x, n))
    return parse


to_1tuple = _ntuple(1)
to_2tuple = _ntuple(2)
to_3tuple = _ntuple(3)
to_4tuple = _ntuple(4)
to_ntuple = _ntuple


class tongdao(nn.Module):
    def __init__(self, in_channel):
        super().__init__()
        self.avg_pool = nn.AdaptiveAvgPool2d(1)
        self.fc = nn.Conv2d(in_channel, 1, kernel_size=1, bias=False)
        self.relu = nn.ReLU(inplace=True)

    def forward(self, x):
        b, c, _, _ = x.size()
        y = self.avg_pool(x)
        y = self.fc(y)
        y = self.relu(y)
        y = nn.functional.interpolate(y, size=(x.size(2), x.size(3)), mode='nearest')
        return x * y.expand_as(x)


class kongjian(nn.Module):
    def __init__(self, in_channel):
        super().__init__()
        self.Conv1x1 = nn.Conv2d(in_channel, 1, kernel_size=1, bias=False)
        self.norm = nn.Sigmoid()

    def forward(self, x):
        y = self.Conv1x1(x)
        y = self.norm(y)
        return x * y


class hebing(nn.Module):
    def __init__(self, in_channel):
        super().__init__()
        self.tongdao = tongdao(in_channel)
        self.kongjian = kongjian(in_channel)

    def forward(self, U):
        U_kongjian = self.kongjian(U)
        U_tongdao = self.tongdao(U)
        return torch.max(U_tongdao, U_kongjian)


class MDFA(nn.Module):
    def __init__(self, dim_in, dim_out, rate=1, bn_mom=0.1):
        super(MDFA, self).__init__()
        self.branch1 = nn.Sequential(
            nn.Conv2d(dim_in, dim_out, 1, 1, padding=0, dilation=rate, bias=True),
            nn.BatchNorm2d(dim_out, momentum=bn_mom),
            nn.ReLU(inplace=True),
        )
        self.branch2 = nn.Sequential(
            nn.Conv2d(dim_in, dim_out, 3, 1, padding=6 * rate, dilation=6 * rate, bias=True),
            nn.BatchNorm2d(dim_out, momentum=bn_mom),
            nn.ReLU(inplace=True),
        )
        self.branch3 = nn.Sequential(
            nn.Conv2d(dim_in, dim_out, 3, 1, padding=12 * rate, dilation=12 * rate, bias=True),
            nn.BatchNorm2d(dim_out, momentum=bn_mom),
            nn.ReLU(inplace=True),
        )
        self.branch4 = nn.Sequential(
            nn.Conv2d(dim_in, dim_out, 3, 1, padding=18 * rate, dilation=18 * rate, bias=True),
            nn.BatchNorm2d(dim_out, momentum=bn_mom),
            nn.ReLU(inplace=True),
        )
        self.branch5_conv = nn.Conv2d(dim_in, dim_out, 1, 1, 0, bias=True)
        self.branch5_bn = nn.BatchNorm2d(dim_out, momentum=bn_mom)
        self.branch5_relu = nn.ReLU(inplace=True)

        self.conv_cat = nn.Sequential(
            nn.Conv2d(dim_out * 5, dim_out, 1, 1, padding=0, bias=True),
            nn.BatchNorm2d(dim_out, momentum=bn_mom),
            nn.ReLU(inplace=True),
        )
        self.Hebing = hebing(in_channel=dim_out * 5)

    def forward(self, x):
        [b, c, row, col] = x.size()
        conv1x1 = self.branch1(x)
        conv3x3_1 = self.branch2(x)
        conv3x3_2 = self.branch3(x)
        conv3x3_3 = self.branch4(x)
        
        global_feature = torch.mean(x, 2, True)
        global_feature = torch.mean(global_feature, 3, True)
        global_feature = self.branch5_conv(global_feature)
        global_feature = self.branch5_bn(global_feature)
        global_feature = self.branch5_relu(global_feature)
        global_feature = F.interpolate(global_feature, (row, col), None, 'bilinear', True)
        
        feature_cat = torch.cat([conv1x1, conv3x3_1, conv3x3_2, conv3x3_3, global_feature], dim=1)
        larry = self.Hebing(feature_cat)
        larry_feature_cat = larry * feature_cat
        result = self.conv_cat(larry_feature_cat)
        return result


def global_median_pooling(x):
    median_pooled = torch.median(x.view(x.size(0), x.size(1), -1), dim=2)[0]
    median_pooled = median_pooled.view(x.size(0), x.size(1), 1, 1)
    return median_pooled


class ChannelAttention(nn.Module):
    def __init__(self, input_channels, internal_neurons):
        super(ChannelAttention, self).__init__()
        self.fc1 = nn.Conv2d(in_channels=input_channels, out_channels=internal_neurons, 
                             kernel_size=1, stride=1, bias=True)
        self.fc2 = nn.Conv2d(in_channels=internal_neurons, out_channels=input_channels, 
                             kernel_size=1, stride=1, bias=True)
        self.input_channels = input_channels

    def forward(self, inputs):
        avg_pool = F.adaptive_avg_pool2d(inputs, output_size=(1, 1))
        max_pool = F.adaptive_max_pool2d(inputs, output_size=(1, 1))
        median_pool = global_median_pooling(inputs)

        avg_out = self.fc1(avg_pool)
        avg_out = F.relu(avg_out, inplace=True)
        avg_out = self.fc2(avg_out)
        avg_out = torch.sigmoid(avg_out)

        max_out = self.fc1(max_pool)
        max_out = F.relu(max_out, inplace=True)
        max_out = self.fc2(max_out)
        max_out = torch.sigmoid(max_out)

        median_out = self.fc1(median_pool)
        median_out = F.relu(median_out, inplace=True)
        median_out = self.fc2(median_out)
        median_out = torch.sigmoid(median_out)

        out = avg_out + max_out + median_out
        return out


class MECS(nn.Module):
    def __init__(self, in_channels, out_channels, channel_attention_reduce=4):
        super(MECS, self).__init__()
        self.C = in_channels
        self.O = out_channels
        assert in_channels == out_channels, "Input and output channels must be the same"
        
        self.channel_attention = ChannelAttention(input_channels=in_channels,
                                                  internal_neurons=in_channels // channel_attention_reduce)
        self.initial_depth_conv = nn.Conv2d(in_channels, in_channels, kernel_size=5, padding=2, groups=in_channels)
        self.depth_convs = nn.ModuleList([
            nn.Conv2d(in_channels, in_channels, kernel_size=(1, 7), padding=(0, 3), groups=in_channels),
            nn.Conv2d(in_channels, in_channels, kernel_size=(7, 1), padding=(3, 0), groups=in_channels),
            nn.Conv2d(in_channels, in_channels, kernel_size=(1, 11), padding=(0, 5), groups=in_channels),
            nn.Conv2d(in_channels, in_channels, kernel_size=(11, 1), padding=(5, 0), groups=in_channels),
            nn.Conv2d(in_channels, in_channels, kernel_size=(1, 21), padding=(0, 10), groups=in_channels),
            nn.Conv2d(in_channels, in_channels, kernel_size=(21, 1), padding=(10, 0), groups=in_channels),
        ])
        self.pointwise_conv = nn.Conv2d(in_channels, in_channels, kernel_size=1, padding=0)
        self.act = nn.GELU()

    def forward(self, inputs):
        inputs = self.pointwise_conv(inputs)
        inputs = self.act(inputs)

        channel_att_vec = self.channel_attention(inputs)
        inputs = channel_att_vec * inputs

        initial_out = self.initial_depth_conv(inputs)
        spatial_outs = [conv(initial_out) for conv in self.depth_convs]
        spatial_out = sum(spatial_outs)

        spatial_att = self.pointwise_conv(spatial_out)
        out = spatial_att * inputs
        out = self.pointwise_conv(out)
        return out


class DynamicGatingFusion(nn.Module):
    def __init__(self, dim):
        super().__init__()
        self.mdfa = MDFA(dim_in=dim, dim_out=dim)
        self.mecs = MECS(in_channels=dim, out_channels=dim)
        
        self.gate_conv = nn.Sequential(
            nn.Conv2d(dim * 2, dim, 1),
            nn.BatchNorm2d(dim),
            nn.ReLU(),
            nn.Conv2d(dim, 2, 1),
            nn.Sigmoid()
        )
        
        self.transform = nn.Conv2d(dim * 2, dim, 1)
        
    def forward(self, x):
        mdfa_out = self.mdfa(x)
        mecs_out = self.mecs(x)
        
        concat_feat = torch.cat([mdfa_out, mecs_out], dim=1)
        gates = self.gate_conv(concat_feat)  # B, 2, H, W
        
        gated_mdfa = mdfa_out * gates[:, 0:1, :, :]
        gated_mecs = mecs_out * gates[:, 1:2, :, :]
        
        fused = gated_mdfa + gated_mecs
        transformed = self.transform(concat_feat)
        
        return fused + transformed


class PatchEmbed(nn.Module):
    def __init__(self, img_size=224, patch_size=4, in_chans=3, embed_dim=96, norm_layer=None):
        super().__init__()
        img_size = to_2tuple(img_size)
        patch_size = to_2tuple(patch_size)
        patches_resolution = [img_size[0] // patch_size[0], img_size[1] // patch_size[1]]
        self.img_size = img_size
        self.patch_size = patch_size
        self.patches_resolution = patches_resolution
        self.num_patches = patches_resolution[0] * patches_resolution[1]

        self.in_chans = in_chans
        self.embed_dim = embed_dim
        self.proj = nn.Conv2d(in_chans, embed_dim, kernel_size=patch_size, stride=patch_size)
        if norm_layer is not None:
            self.norm = norm_layer(embed_dim)
        else:
            self.norm = None

    def forward(self, x):
        x = self.proj(x)
        Hp, Wp = x.shape[2], x.shape[3]
        x = x.flatten(2).transpose(1, 2)
        if self.norm is not None:
            x = self.norm(x)
        return x, (Hp, Wp)


class Mlp(nn.Module):
    def __init__(self, in_features, hidden_features=None, out_features=None, act_layer=nn.GELU, drop=0.):
        super().__init__()
        out_features = out_features or in_features
        hidden_features = hidden_features or in_features
        
        self.fc1 = nn.Linear(in_features, hidden_features)
        self.act = act_layer()
        self.fc2 = nn.Linear(hidden_features, out_features)
        self.drop = nn.Dropout(drop)

    def forward(self, x):
        x = self.fc1(x)
        x = self.act(x)
        x = self.drop(x)
        x = self.fc2(x)
        x = self.drop(x)
        return x


class Enhanced_DGFNet(nn.Module):
    def __init__(self,
                 embed_dim=64,
                 img_size=128,
                 patch_size=4,
                 norm_layer=nn.LayerNorm,
                 num_heads=8,
                 depth=6,
                 drop_rate=0.,
                 num_classes=9,
                 ):
        super(Enhanced_DGFNet, self).__init__()
        
        self.num_features = embed_dim
        
        self.conv0 = nn.Conv2d(30, embed_dim, 3, 1, 1)
        
        self.fusion_module = DynamicGatingFusion(embed_dim)
        
        self.patch_embed = PatchEmbed(
            img_size=img_size,
            patch_size=patch_size,
            in_chans=embed_dim,
            embed_dim=embed_dim,
            norm_layer=norm_layer)        
        
        self.pos_drop = nn.Dropout(p=drop_rate)
        
        self.mlp_head = nn.Sequential(
            Reduce('b d h w -> b d', 'mean'),
            nn.LayerNorm(embed_dim),
            nn.Linear(embed_dim, num_classes)
        )

    def forward(self, x):
        b = x.size(0)
        x = x.squeeze(1)
        
        x = self.conv0(x)
        
        x = self.fusion_module(x)
        x1, (Hp, Wp) = self.patch_embed(x)
        _, _, dim = x1.size()
        x1 = self.pos_drop(x1)
        x1 = x1.view(b, Hp, Wp, dim)
        x1 = x1.permute(0, 3, 1, 2)
        
        x = self.mlp_head(x1)
        return x


def Enhanced_DGFNet_Factory(dataset, emb_dim=128, ps=2):
    dataset_key = str(dataset).strip().lower()
    num_classes_dict = {
        'paviau': 9,
        'pavia_u': 9,
        'pu': 9,
        'pavia': 9,
        'ip': 16,
        'houston': 15,
        'houston13': 15,
        'botswana': 14,
        'ksc': 13,
        'whu-hi-longkou': 9,
        'whu_hi_longkou': 9,
        'longkou': 9,
        'whulk': 9,
        'whu-hi-honghu': 22,
        'whu_hi_honghu': 22,
        'honghu': 22,
        'whuhh': 22,
    }

    num_classes = num_classes_dict.get(dataset_key, 9)

    model = Enhanced_DGFNet(
        embed_dim=emb_dim,
        img_size=13,
        patch_size=ps,
        norm_layer=nn.LayerNorm,
        num_heads=8,
        depth=6,
        drop_rate=0.,
        num_classes=num_classes,
    )
    
    return model


if __name__ == '__main__':
    import time

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    input_tensor = torch.rand(2, 1, 30, 32, 32, device=device)

    print("=" * 80)
    print("DGFNet with Dynamic Gating Fusion of MDFA and MECS")
    print("=" * 80)
    print(f"Running on: {device}")
    if torch.cuda.is_available():
        print(f"CUDA build: {torch.version.cuda}")

    model = Enhanced_DGFNet_Factory(
        dataset='ip',
        emb_dim=128,
        ps=2
    ).to(device)

    output = model(input_tensor)
    print(f"Input size: {input_tensor.size()}")
    print(f"Output size: {output.size()}")

    if profile is not None:
        flops, params = profile(model, inputs=(input_tensor,))
        print(f'\nNumber of model parameters: {params/1e6:.2f} M')
        print(f'Computational cost: {flops/1e9:.2f} G')

    model.eval()
    with torch.no_grad():
        for _ in range(10):
            _ = model(input_tensor)

        if torch.cuda.is_available():
            torch.cuda.synchronize()
        start = time.time()
        for _ in range(100):
            _ = model(input_tensor)
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        end = time.time()

    print(f'Average inference time: {(end - start) / 100 * 1000:.2f} ms')

    print("\n" + "=" * 80)
    print("Description of Dynamic Gate-Controlled Fusion:")
    print("- Uses a gate-controlled network to dynamically learn the importance weights of MDFA and MECS features")
    print("- Adaptively adjusts the contribution of the two features based on the input")
    print("- Includes feature transformation paths to enhance expressive power")
    print("=" * 80)
