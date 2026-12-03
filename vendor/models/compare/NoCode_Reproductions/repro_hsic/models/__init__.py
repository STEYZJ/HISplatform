from .bissformer import BiSSFormer
from .dbhgcn import DBHGCN
from .miefsl import MIEFSL, mie_loss
from .mscdm import DPPDMLMSCNN, MetricStructuredLoss
from .plgcn import PLGCNClassifier
from .s2dbft import S2DBFT


PATCH_MODELS = {
    "mscdm": DPPDMLMSCNN,
    "bissformer": BiSSFormer,
    "s2dbft": S2DBFT,
    "miefsl": MIEFSL,
    "plgcn": PLGCNClassifier,
}


def build_patch_model(name: str, in_channels: int, num_classes: int, patch_size: int, args):
    if name == "mscdm":
        return DPPDMLMSCNN(
            in_channels=in_channels,
            num_classes=num_classes,
            patch_size=patch_size,
            mode=args.mscdm_mode,
            feature_dim=args.feature_dim,
            metric_dim=args.metric_dim,
            dropout=args.dropout,
        )
    if name == "bissformer":
        return BiSSFormer(
            in_channels=in_channels,
            num_classes=num_classes,
            patch_size=patch_size,
            embed_dim=args.embed_dim,
            groups=args.groups,
            partition_size=args.partition_size,
            heads=args.heads,
            binary=not args.full_precision,
        )
    if name == "s2dbft":
        return S2DBFT(
            in_channels=in_channels,
            num_classes=num_classes,
            patch_size=patch_size,
            hidden_dim=args.hidden_dim,
            heads=args.heads,
        )
    if name == "miefsl":
        return MIEFSL(
            in_channels=in_channels,
            num_classes=num_classes,
            patch_size=patch_size,
            feature_dim=args.feature_dim,
        )
    if name == "plgcn":
        return PLGCNClassifier(
            in_channels=in_channels,
            num_classes=num_classes,
            patch_size=patch_size,
            feature_dim=args.feature_dim,
        )
    raise ValueError(f"Unknown patch model: {name}")


def count_parameters(model) -> int:
    return sum(p.numel() for p in model.parameters() if p.requires_grad)
