"""Band-Split RoFormer (inference only), for the Vocal Remover's "Best" quality.

A trimmed copy of the model from ZFTurbo's Music-Source-Separation-Training
(MIT License, (c) 2024 Roman Solovyev), itself based on Phil Wang's
BS-RoFormer (MIT License). Training losses, checkpointing, linear attention
and the einops / beartype / rotary-embedding-torch dependencies were removed;
module and parameter names are unchanged so published checkpoints load as-is.
Paper: Lu et al., "Music Source Separation with Band-Split RoPE Transformer", 2023.
"""
from __future__ import annotations

import torch
import torch.nn.functional as F
from torch import nn


class RMSNorm(nn.Module):
    def __init__(self, dim):
        super().__init__()
        self.scale = dim ** 0.5
        self.gamma = nn.Parameter(torch.ones(dim))

    def forward(self, x):
        return F.normalize(x, dim=-1) * self.scale * self.gamma


class RotaryEmbedding(nn.Module):
    """Same maths and parameter name ("freqs") as rotary-embedding-torch's defaults."""

    def __init__(self, dim, theta=10000):
        super().__init__()
        freqs = 1.0 / (theta ** (torch.arange(0, dim, 2)[: dim // 2].float() / dim))
        self.freqs = nn.Parameter(freqs, requires_grad=False)
        self._cache: dict = {}

    def _cos_sin(self, n, device, dtype):
        key = (n, device, dtype)
        if key not in self._cache:
            t = torch.arange(n, device=device, dtype=self.freqs.dtype)
            f = torch.einsum("i,j->ij", t, self.freqs.to(device)).repeat_interleave(2, dim=-1)
            self._cache = {key: (f.cos().to(dtype), f.sin().to(dtype))}
        return self._cache[key]

    def rotate_queries_or_keys(self, t):
        cos, sin = self._cos_sin(t.shape[-2], t.device, t.dtype)
        x = t.unflatten(-1, (-1, 2))
        x1, x2 = x.unbind(-1)
        rot = torch.stack((-x2, x1), dim=-1).flatten(-2)
        return t * cos + rot * sin


class FeedForward(nn.Module):
    def __init__(self, dim, mult=4):
        super().__init__()
        inner = int(dim * mult)
        self.net = nn.Sequential(RMSNorm(dim), nn.Linear(dim, inner), nn.GELU(), nn.Dropout(0.0),
                                 nn.Linear(inner, dim), nn.Dropout(0.0))

    def forward(self, x):
        return self.net(x)


class Attention(nn.Module):
    def __init__(self, dim, heads=8, dim_head=64, rotary_embed=None):
        super().__init__()
        self.heads = heads
        inner = heads * dim_head
        self.rotary_embed = rotary_embed
        self.norm = RMSNorm(dim)
        self.to_qkv = nn.Linear(dim, inner * 3, bias=False)
        self.to_gates = nn.Linear(dim, heads)
        self.to_out = nn.Sequential(nn.Linear(inner, dim, bias=False), nn.Dropout(0.0))

    def forward(self, x):
        x = self.norm(x)
        b, n, _ = x.shape
        q, k, v = self.to_qkv(x).view(b, n, 3, self.heads, -1).permute(2, 0, 3, 1, 4)
        if self.rotary_embed is not None:
            q = self.rotary_embed.rotate_queries_or_keys(q)
            k = self.rotary_embed.rotate_queries_or_keys(k)
        out = F.scaled_dot_product_attention(q, k, v)
        out = out * self.to_gates(x).permute(0, 2, 1).unsqueeze(-1).sigmoid()
        return self.to_out(out.transpose(1, 2).reshape(b, n, -1))


class Transformer(nn.Module):
    def __init__(self, *, dim, depth, dim_head=64, heads=8, rotary_embed=None):
        super().__init__()
        self.layers = nn.ModuleList([
            nn.ModuleList([Attention(dim, heads, dim_head, rotary_embed), FeedForward(dim)]) for _ in range(depth)])
        self.norm = nn.Identity()

    def forward(self, x):
        for attn, ff in self.layers:
            x = attn(x) + x
            x = ff(x) + x
        return x


class BandSplit(nn.Module):
    def __init__(self, dim, dim_inputs):
        super().__init__()
        self.dim_inputs = dim_inputs
        self.to_features = nn.ModuleList([nn.Sequential(RMSNorm(d), nn.Linear(d, dim)) for d in dim_inputs])

    def forward(self, x):
        return torch.stack([f(s) for s, f in zip(x.split(self.dim_inputs, dim=-1), self.to_features)], dim=-2)


def _mlp(dim_in, dim_out, dim_hidden, depth):
    dims = (dim_in, *((dim_hidden,) * (depth - 1)), dim_out)
    net = []
    for i, (a, b) in enumerate(zip(dims[:-1], dims[1:])):
        net.append(nn.Linear(a, b))
        if i < len(dims) - 2:
            net.append(nn.Tanh())
    return nn.Sequential(*net)


class MaskEstimator(nn.Module):
    def __init__(self, dim, dim_inputs, depth, mlp_expansion_factor=4):
        super().__init__()
        self.to_freqs = nn.ModuleList([
            nn.Sequential(_mlp(dim, d * 2, dim * mlp_expansion_factor, depth), nn.GLU(dim=-1)) for d in dim_inputs])

    def forward(self, x):
        return torch.cat([m(b) for b, m in zip(x.unbind(dim=-2), self.to_freqs)], dim=-1)


class BSRoformer(nn.Module):
    def __init__(self, dim, *, depth, stereo=True, num_stems=1, time_transformer_depth=1,
                 freq_transformer_depth=1, freqs_per_bands=(), dim_head=64, heads=8,
                 stft_n_fft=2048, stft_hop_length=441, stft_win_length=2048, stft_normalized=False,
                 mask_estimator_depth=2, mlp_expansion_factor=4, **_ignored):
        super().__init__()
        self.audio_channels = 2 if stereo else 1
        self.num_stems = num_stems
        time_rot, freq_rot = RotaryEmbedding(dim_head), RotaryEmbedding(dim_head)
        kw = dict(dim=dim, heads=heads, dim_head=dim_head)
        self.layers = nn.ModuleList([
            nn.ModuleList([Transformer(depth=time_transformer_depth, rotary_embed=time_rot, **kw),
                           Transformer(depth=freq_transformer_depth, rotary_embed=freq_rot, **kw)])
            for _ in range(depth)])
        self.final_norm = RMSNorm(dim)
        self.stft_kwargs = dict(n_fft=stft_n_fft, hop_length=stft_hop_length, win_length=stft_win_length,
                                normalized=stft_normalized)
        self.win_length = stft_win_length
        assert sum(freqs_per_bands) == stft_n_fft // 2 + 1
        dims = tuple(2 * f * self.audio_channels for f in freqs_per_bands)
        self.band_split = BandSplit(dim, dims)
        self.mask_estimators = nn.ModuleList([
            MaskEstimator(dim, dims, mask_estimator_depth, mlp_expansion_factor) for _ in range(num_stems)])

    def _stft(self, x, window):
        try:
            return torch.stft(x, **self.stft_kwargs, window=window, return_complex=True)
        except (RuntimeError, NotImplementedError):  # some MPS builds lack FFT ops
            return torch.stft(x.cpu(), **self.stft_kwargs, window=window.cpu(), return_complex=True).to(x.device)

    def _istft(self, x, window, length):
        try:
            return torch.istft(x, **self.stft_kwargs, window=window, length=length)
        except (RuntimeError, NotImplementedError):
            return torch.istft(x.cpu(), **self.stft_kwargs, window=window.cpu(), length=length).to(window.device)

    def forward(self, raw):  # raw: (b, s, t) -> (b, stems, s, t)
        b, s, t = raw.shape
        window = torch.hann_window(self.win_length, device=raw.device)
        spec = torch.view_as_real(self._stft(raw.reshape(b * s, t), window))  # (b*s, f, n, 2)
        f, n = spec.shape[1], spec.shape[2]
        spec = spec.reshape(b, s, f, n, 2).permute(0, 2, 1, 3, 4).reshape(b, f * s, n, 2)  # (b, f s, n, 2)
        x = spec.permute(0, 2, 1, 3).reshape(b, n, -1)  # (b, n, (f s c))
        x = self.band_split(x)  # (b, n, bands, d)
        for time_tf, freq_tf in self.layers:
            bands = x.shape[2]
            x = x.permute(0, 2, 1, 3).reshape(b * bands, n, -1)
            x = time_tf(x)
            x = x.reshape(b, bands, n, -1).permute(0, 2, 1, 3).reshape(b * n, bands, -1)
            x = freq_tf(x)
            x = x.reshape(b, n, bands, -1)
        x = self.final_norm(x)
        mask = torch.stack([m(x) for m in self.mask_estimators], dim=1)  # (b, stems, n, (f s c))
        mask = mask.reshape(b, self.num_stems, n, f * s, 2).permute(0, 1, 3, 2, 4)
        out = torch.view_as_complex(spec.unsqueeze(1).contiguous()) * torch.view_as_complex(mask.contiguous())
        out = out.reshape(b, self.num_stems, f, s, n).permute(0, 1, 3, 2, 4).reshape(-1, f, n)
        out[:, 0] = 0.0  # zero DC, as in the reference implementation
        audio = self._istft(out, window, t)
        return audio.reshape(b, self.num_stems, s, -1)
