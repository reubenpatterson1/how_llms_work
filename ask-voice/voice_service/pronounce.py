import re

PRONUNCIATIONS: dict[str, str] = {
    "QLoRA": "cue Laura",
    "LoRA": "Laura",
    "KV cache": "K V cache",
    "KV": "K V",
    "softmax": "soft max",
    "vLLM": "V L L M",
    "JSON": "jay-son",
    "YAML": "yam-ul",
    "kubectl": "kube control",
    "k8s": "kubernetes",
    "CI/CD": "C I C D",
    "PoC": "P O C",
    "Qwen": "chwen",
}

_KEYS = sorted(PRONUNCIATIONS, key=len, reverse=True)
_RE = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(k) for k in _KEYS) + r")(?![\w-])")


def respell(text: str) -> str:
    return _RE.sub(lambda m: PRONUNCIATIONS[m.group(0)], text)
