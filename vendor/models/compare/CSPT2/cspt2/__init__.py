"""CSPT2: independent reproduction of the CP-Transformer (TGRS 2025).

Model code is derived only from the paper (Fig. 2/3/5, Eqs. (1)-(12)); the
data split follows the Mamba_test mainline ``reference_protocol``.
"""

from . import data, metrics, model, train

__all__ = ["data", "metrics", "model", "train"]
__version__ = "1.0.0"
