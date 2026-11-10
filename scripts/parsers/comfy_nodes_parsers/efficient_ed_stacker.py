"""Efficiency Nodes ED: LoRA Stacker / Embedding Stacker。

- LoRA Stacker 💬ED: input_mode 为 simple 时权重取 lora_wt_N, 为
  advanced 时取 model_str_N; 名为 "None"、权重为 0 的槽位跳过。
  其 lora_stack 输入可能连接 Embedding Stacker, 需继续回溯。
- Embedding Stacker 💬ED: positive/negative_embedding_N 记录为嵌入模型,
  不修改提示词 (ED 节点本身会把 embedding: 标签写入提示词, 这里只记录
  模型关联, 避免提示词重复)。
"""
MODEL_TYPES = ("LoRA Stacker 💬ED", "Embedding Stacker 💬ED")

_MAX_STACK_ITEMS = 9


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_float(value, default: float = 1.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _model_name(value) -> str:
    if not isinstance(value, str):
        return ""
    name = value.strip()
    return "" if not name or name.lower() == "none" else name


def _stack_loras(inputs, ctx) -> list[dict]:
    # 节点模式为 simple / advanced
    advanced = "adv" in str(inputs.get("input_mode") or "").lower()
    count = _as_int(inputs.get("lora_count"), 0)
    limit = count if count > 0 else _MAX_STACK_ITEMS
    result = []
    for index in range(1, min(limit, _MAX_STACK_ITEMS) + 1):
        if inputs.get(f"lora_name_{index}_toggle") is False:
            continue
        name = _model_name(inputs.get(f"lora_name_{index}"))
        if not name:
            continue
        if advanced:
            weight = _as_float(inputs.get(f"model_str_{index}"), 1.0)
        else:
            weight = _as_float(inputs.get(f"lora_wt_{index}"), 1.0)
        if weight == 0:
            continue
        result.append(ctx.lora(name, weight))
    return result


def _stack_embeddings(inputs, ctx) -> None:
    for side in ("positive", "negative"):
        count = _as_int(inputs.get(f"{side}_embeddings_count"), 0)
        prefix = "pos" if side == "positive" else "neg"
        for index in range(1, min(count, _MAX_STACK_ITEMS) + 1):
            if inputs.get(f"{side}_embedding_{index}_toggle") is False:
                continue
            name = _model_name(inputs.get(f"{side}_embedding_{index}"))
            if not name:
                continue
            # 不同版本的 ED 节点使用 emphasis / weight 两种键名
            weight = inputs.get(f"{side}_emphasis_{index}")
            if weight is None:
                weight = inputs.get(f"{prefix}_weight_{index}")
            if weight is None:
                weight = inputs.get(f"{side}_weight_{index}", 1.0)
            if _as_float(weight, 1.0) == 0:
                continue
            ctx.embedding(name, weight)


def extract_model(inputs, ctx, class_type):
    if class_type == "LoRA Stacker 💬ED":
        loras = _stack_loras(inputs, ctx)
        checkpoint, upstream = ctx.model(inputs.get("lora_stack"))
        return checkpoint, loras + upstream, None
    _stack_embeddings(inputs, ctx)
    checkpoint, upstream = ctx.model(inputs.get("lora_stack"))
    return checkpoint, upstream, None
