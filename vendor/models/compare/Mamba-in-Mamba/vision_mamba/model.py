from my_models.MiM_v3 import VisionEncoderMambaBlock as _VisionEncoderMambaBlock


class VisionEncoderMambaBlock(_VisionEncoderMambaBlock):
    def __init__(self, dim, dt_rank, dim_inner, d_state, num_tokens=25):
        super().__init__(
            dim=dim,
            dt_rank=dt_rank,
            dim_inner=dim_inner,
            d_state=d_state,
            num_tokens=num_tokens,
        )
