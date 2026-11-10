"""Efficient Loader: 同时加载 checkpoint 与 LoRA 堆 (Baked VAE 不入库)。

同时支持 efficiency-nodes-comfyui 的 `Efficient Loader` 与
efficiency-nodes-ED 的 `Efficient Loader 💬ED`。
ED 版本的 `ckpt_name` 为 "🔌 ext model input" 时表示模型来自上下文,
不记录为 checkpoint。
"""
MODEL_TYPES = ("Efficient Loader", "Efficient Loader 💬ED")
PROMPT_TYPES = ("Efficient Loader", "Efficient Loader 💬ED")

_EMPTY_CHECKPOINTS = {"none", "🔌 ext model input"}


def extract_model(inputs, ctx, _class_type):
    checkpoint = inputs.get("ckpt_name")
    if not isinstance(checkpoint, str) or not checkpoint.strip() \
            or checkpoint.strip().lower() in _EMPTY_CHECKPOINTS:
        checkpoint = None
    loras = ctx.loras(inputs.get("lora_stack"))
    lora_name = inputs.get("lora_name")
    if isinstance(lora_name, str) and lora_name.strip() \
            and lora_name.strip().lower() != "none":
        loras.append(ctx.lora(lora_name, inputs.get("lora_model_strength", 1.0)))
    return checkpoint, loras, None


def extract_prompt(inputs, side, ctx):
    return ctx.prompt(inputs.get(side), side)
