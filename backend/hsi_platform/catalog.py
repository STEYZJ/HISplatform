from __future__ import annotations

"""Known dataset catalogue.

The catalogue is intentionally permissive: directory scanning still works for
unknown datasets, while known datasets get class names, colours and default
protocols.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DatasetSpec:
    slug: str
    name: str
    aliases: tuple[str, ...] = ()
    class_names: tuple[str, ...] = ()
    default_patch_size: int = 13
    description: str = ""
    bands: int | None = None
    default_protocol: str = ""
    extra: dict = field(default_factory=dict)


DATASETS: dict[str, DatasetSpec] = {
    "Indian_pines": DatasetSpec(
        slug="Indian_pines",
        name="Indian Pines",
        aliases=("indian-pines", "indianpines", "ip", "indian_pines"),
        class_names=(
            "Alfalfa", "Corn-notill", "Corn-mintill", "Corn", "Grass-pasture",
            "Grass-trees", "Grass-pasture-mowed", "Hay-windrowed", "Oats",
            "Soybean-notill", "Soybean-mintill", "Soybean-clean", "Wheat",
            "Woods", "Buildings-Grass-Trees-Drives", "Stone-Steel-Towers",
        ),
        default_patch_size=13,
        description="Indian Pines 145×145×200 AVIRIS scene, 16 classes.",
        bands=200,
        default_protocol="10% stratified",
    ),
    "PaviaU": DatasetSpec(
        slug="PaviaU",
        name="Pavia University",
        aliases=("paviau", "pavia-university", "pu", "pavia_u"),
        class_names=(
            "Asphalt", "Meadows", "Gravel", "Trees", "Painted metal sheets",
            "Bare soil", "Bitumen", "Self-blocking bricks", "Shadows",
        ),
        default_patch_size=13,
        description="Pavia University 610×340×103 ROSIS scene, 9 classes.",
        bands=103,
        default_protocol="200/class",
    ),
    "Pavia": DatasetSpec(
        slug="Pavia",
        name="Pavia Centre",
        aliases=("pavia-centre", "paviac"),
        class_names=(
            "Water", "Trees", "Asphalt", "Self-blocking bricks", "Bitumen",
            "Tiles", "Shadows", "Meadows", "Bare soil",
        ),
        default_patch_size=13,
        description="Pavia Centre 1096×715×102 ROSIS scene.",
        bands=102,
    ),
    "Salinas": DatasetSpec(
        slug="Salinas",
        name="Salinas",
        aliases=("salinas", "sa"),
        class_names=(
            "Brocoli-green-weeds-1", "Brocoli-green-weeds-2", "Fallow",
            "Fallow-rough-plow", "Fallow-smooth", "Stubble", "Celery",
            "Grapes-untrained", "Soil-vinyard-develop", "Corn-senesced-green-weeds",
            "Lettuce-romaine-4wk", "Lettuce-romaine-5wk", "Lettuce-romaine-6wk",
            "Lettuce-romaine-7wk", "Vinyard-untrained", "Vinyard-trellis",
        ),
        default_patch_size=13,
        description="Salinas 512×217×204 AVIRIS scene, 16 classes.",
        bands=204,
        default_protocol="200/class",
    ),
    "KSC": DatasetSpec(
        slug="KSC",
        name="Kennedy Space Center",
        aliases=("ksc", "kennedy-space-center"),
        class_names=(
            "Scrub", "Willow swamp", "CP hammock", "Slash pine", "Oak-broadleaf",
            "Hardwood", "Swamp", "Graminoid marsh", "Spartina marsh",
            "Cattail marsh", "Salt marsh", "Mud flats", "Water",
        ),
        default_patch_size=13,
        description="KSC 512×614×176 AVIRIS scene, 13 classes.",
        bands=176,
        default_protocol="20/class",
    ),
    "Botswana": DatasetSpec(
        slug="Botswana",
        name="Botswana",
        aliases=("botswana",),
        class_names=(
            "Water", "Hippo grass", "Floodplain grasses 1", "Floodplain grasses 2",
            "Reeds", "Riparian", "Firescar", "Island interior",
            "Acacia woodlands", "Acacia shrublands", "Acacia grasslands",
            "Short mopane", "Mixed mopane", "Exposed soils",
        ),
        default_patch_size=13,
        description="Botswana 1476×256×145 Hyperion scene, 14 classes.",
        bands=145,
        default_protocol="20/class",
    ),
    "Houston": DatasetSpec(
        slug="Houston",
        name="Houston 2013",
        aliases=("houston", "houston-2013", "houstonu"),
        class_names=(
            "Healthy grass", "Stressed grass", "Synthetic grass", "Trees",
            "Soil", "Water", "Residential", "Commercial", "Road",
            "Highway", "Railway", "Parking lot 1", "Parking lot 2",
            "Tennis court", "Running track",
        ),
        default_patch_size=13,
        description="Houston 2013 349×1905×144 scene, 15 classes.",
        bands=144,
        default_protocol="official",
    ),
    "HoustonU": DatasetSpec(
        slug="HoustonU",
        name="Houston University",
        aliases=("houstonu", "houston-university"),
        class_names=(),
        default_patch_size=13,
        description="Houston University scene.",
    ),
    "WHU-Hi-HanChuan": DatasetSpec(
        slug="WHU-Hi-HanChuan",
        name="WHU-Hi-HanChuan",
        aliases=("whu-hi-hanchuan", "hanchuan", "hh"),
        class_names=(
            "Strawberry", "Cowpea", "Soybean", "Sorghum", "Water spinach",
            "Watermelon", "Greens", "Trees", "Grass", "Red roof",
            "Gray roof", "Plastic", "Bare soil", "Road", "Bright object", "Water",
        ),
        default_patch_size=13,
        description="WHU-Hi-HanChuan 1217×303×274 UAV scene, 16 classes.",
        bands=274,
        default_protocol="200/class",
    ),
    "WHU-Hi-HongHu": DatasetSpec(
        slug="WHU-Hi-HongHu",
        name="WHU-Hi-HongHu",
        aliases=("whu-hi-honghu", "honghu"),
        class_names=(),
        default_patch_size=13,
        description="WHU-Hi-HongHu 940×475×270 UAV scene, 22 classes.",
        bands=270,
        default_protocol="200/class",
    ),
    "WHU-Hi-LongKou": DatasetSpec(
        slug="WHU-Hi-LongKou",
        name="WHU-Hi-LongKou",
        aliases=("whu-hi-longkou", "longkou"),
        class_names=(
            "Corn", "Cotton", "Sesame", "Broad-leaf soybean", "Narrow-leaf soybean",
            "Rice", "Water", "Roads and houses", "Mixed weed",
        ),
        default_patch_size=13,
        description="WHU-Hi-LongKou 550×400×270 UAV scene, 9 classes.",
        bands=270,
        default_protocol="200/class",
    ),
    "Xiongan": DatasetSpec(
        slug="Xiongan",
        name="Xiong'an",
        aliases=("xiongan", "xiong-an"),
        class_names=(),
        default_patch_size=13,
        description="Xiong'an UAV hyperspectral scene.",
    ),
    "Xuzhou": DatasetSpec(
        slug="Xuzhou",
        name="Xuzhou",
        aliases=("xuzhou",),
        class_names=(),
        default_patch_size=13,
        description="Xuzhou UAV hyperspectral scene.",
    ),
    "chikusei": DatasetSpec(
        slug="chikusei",
        name="Chikusei",
        aliases=("chikusei",),
        class_names=(),
        default_patch_size=13,
        description="Chikusei 2517×2335×128 airborne scene.",
    ),
    "urban": DatasetSpec(
        slug="urban",
        name="Urban",
        aliases=("urban",),
        class_names=(),
        default_patch_size=13,
        description="Urban 307×307×162 scene.",
    ),
    "Washington_DC": DatasetSpec(
        slug="Washington_DC",
        name="Washington DC Mall",
        aliases=("washington-dc", "washington_dc", "dc"),
        class_names=(),
        default_patch_size=13,
        description="Washington DC Mall 1208×307×191 scene.",
    ),
}


def find_spec(name: str) -> DatasetSpec | None:
    key = name.strip().lower().replace(" ", "-").replace("_", "-")
    for spec in DATASETS.values():
        if spec.slug.lower() == key:
            return spec
        if key in {a.lower().replace("_", "-") for a in spec.aliases}:
            return spec
        if spec.name.lower().replace(" ", "-") == key:
            return spec
    return None


def display_name(name: str) -> str:
    spec = find_spec(name)
    return spec.name if spec else name
