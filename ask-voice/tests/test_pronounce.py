from voice_service.pronounce import PRONUNCIATIONS, respell
def test_entries_exact():
    assert PRONUNCIATIONS == {"QLoRA": "cue Laura", "LoRA": "Laura", "KV cache": "K V cache", "KV": "K V", "softmax": "soft max",
        "vLLM": "V L L M", "JSON": "jay-son", "YAML": "yam-ul", "kubectl": "kube control", "k8s": "kubernetes",
        "CI/CD": "C I C D", "PoC": "P O C", "Qwen": "chwen"}
def test_order_and_boundaries():
    assert respell("QLoRA and LoRA") == "cue Laura and Laura"
    assert respell("the KV cache, then KV.") == "the K V cache, then K V."
    assert respell("k8s. CI/CD for a PoC") == "kubernetes. C I C D for a P O C"
    for same in ["my-JSON", "JSON-ish", "JSONL", "json", "Qwen3", "softmaxed"]:
        assert respell(same) == same
    assert respell("Use JSON with vLLM.") == "Use jay-son with V L L M."
