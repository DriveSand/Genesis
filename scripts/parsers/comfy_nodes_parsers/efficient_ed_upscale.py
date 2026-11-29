"""Efficiency Nodes ED: Ultimate SD Upscale（仅记录放大模型）。"""
UPSCALE_TYPES = ("Ultimate SD Upscale 💬ED",)


def extract_upscale(inputs, ctx):
    name = inputs.get("upscale_model")
    if isinstance(name, str) and name.strip():
        return name
    return ctx.upscale(name)
