"""Isolated FP16 experiment for a single 16 kHz dictation stream on CUDA."""

from __future__ import annotations

from importlib import metadata, util
from pathlib import Path
import sys

import torch
from transformers import StaticCache


def _backend():
    # Only load the model backend. The package entry point also loads the
    # demo, forced aligner and their optional dependencies.
    dist = metadata.distribution("qwen-asr")
    if dist.version != "0.0.6":
        raise RuntimeError("This experiment is pinned to qwen-asr 0.0.6")
    name = "_cetoura_qwen_transformers"
    if name not in sys.modules:
        path = dist.locate_file("qwen_asr/core/transformers_backend/__init__.py")
        spec = util.spec_from_file_location(name, path)
        module = util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(name, None)
            raise
    return sys.modules[name]


class FP16:
    """One worker owns the model, stream, graph and cache. Calls must be serial."""

    def __init__(self, directory: Path, *, capacity=640, limit=384):
        if capacity <= limit or limit < 1:
            raise ValueError("Leave room for prompt tokens in the cache")
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA unavailable")
        self.limit = limit
        self.capacity = capacity
        backend = _backend()
        self.processor = backend.Qwen3ASRProcessor.from_pretrained(
            str(directory), local_files_only=True, fix_mistral_regex=True
        )
        self.model = backend.Qwen3ASRForConditionalGeneration.from_pretrained(
            str(directory), local_files_only=True, use_safetensors=True, dtype=torch.float16,
            attn_implementation="sdpa",
        ).eval().to("cuda")
        assert all(p.is_cuda and p.dtype == torch.float16 for p in self.model.parameters())
        self.thinker = self.model.thinker
        self.prompt = self.processor.apply_chat_template(
            [{"role": "system", "content": ""},
             {"role": "user", "content": [{"type": "audio", "audio": ""}]}],
            add_generation_prompt=True, tokenize=False,
        )
        self.eos = set(self.model.generation_config.eos_token_id)
        self.graph = None
        self.cache = None

    def _init_cache(self):
        cfg = self.thinker.model.config
        self.cache = StaticCache(config=cfg, max_cache_len=self.capacity)
        self.cache.early_initialization(
            1, cfg.num_key_value_heads, cfg.head_dim, torch.float16, torch.device("cuda")
        )
        self.positions = torch.arange(self.capacity, device="cuda")
        self.pos = torch.zeros(1, dtype=torch.long, device="cuda")
        self.token = torch.zeros((1, 1), dtype=torch.long, device="cuda")

    def _step(self):
        # Use a 4-D mask so its GPU address and shape stay stable across replay.
        mask = (self.positions <= self.pos).view(1, 1, 1, -1)
        hidden = self.thinker.model(
            input_ids=self.token, attention_mask=mask, cache_position=self.pos,
            past_key_values=self.cache, use_cache=True
        ).last_hidden_state
        self.token.copy_(self.thinker.lm_head(hidden).argmax(-1))
        self.pos.add_(1)

    def _capture(self):
        # Warm kernels on a side stream. A real utterance always resets the cache.
        stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):
            for _ in range(3):
                self._step()
        torch.cuda.current_stream().wait_stream(stream)
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, stream=stream):
            self._step()
        self.graph = graph

    def _prefill(self, inputs):
        ids = inputs.input_ids
        n = ids.shape[1]
        self.cache.reset()
        audio = self.thinker.get_audio_features(
            inputs.input_features, feature_attention_mask=inputs.feature_attention_mask
        )
        embeddings = self.thinker.get_input_embeddings()(ids)
        slots = self.thinker.get_placeholder_mask(ids, inputs_embeds=embeddings)
        embeddings = embeddings.masked_scatter(slots, audio.to(embeddings.dtype))
        positions = self.positions[:n]
        causal = self.positions[None, :] <= positions[:, None]
        states = self.thinker.model(
            inputs_embeds=embeddings, attention_mask=causal[None, None],
            cache_position=positions, past_key_values=self.cache, use_cache=True,
        ).last_hidden_state
        # Only the last prompt position predicts the first token.
        self.token.copy_(self.thinker.lm_head(states[:, -1:, :]).argmax(-1))
        self.pos.fill_(n)

    @torch.inference_mode()
    def decode(self, samples, mode="graph"):
        if mode not in ("original", "static", "graph"):
            raise ValueError(mode)
        if samples.ndim != 1 or not samples.size:
            raise ValueError("Expected non-empty mono audio")
        inputs = self.processor(
            text=[self.prompt], audio=[samples], sampling_rate=16000,
            padding=True, return_tensors="pt"
        ).to("cuda", dtype=torch.float16)
        n = inputs.input_ids.shape[1]
        # Never drop prompt or output tokens when a segment exceeds capacity.
        if mode == "original" or n + self.limit > self.capacity:
            self.last_mode = "original"
            ids = self.model.generate(
                **inputs, max_new_tokens=self.limit, do_sample=False,
                pad_token_id=self.model.generation_config.pad_token_id, temperature=None,
            ).sequences[0, n:].tolist()
        else:
            self.last_mode = mode
            if self.cache is None:
                self._init_cache()
            if mode == "graph" and self.graph is None:
                self._capture()
            self._prefill(inputs)
            ids = [self.token.item()]
            advance = self.graph.replay if mode == "graph" else self._step
            while ids[-1] not in self.eos and len(ids) < self.limit:
                advance()
                ids.append(self.token.item())
        if not ids or ids[-1] not in self.eos:
            raise RuntimeError("Generation did not end cleanly")
        self.tokens = ids
        decoded = self.processor.tokenizer.decode(ids, skip_special_tokens=True)
        return decoded.split("<asr_text>", 1)[-1].strip()
