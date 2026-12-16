"""Token-cost estimates from public xAI list prices.

Prices are USD per 1 million tokens for standard-context on-demand calls
(prompts under 200K tokens). They come from the xAI docs for
grok-4.20-0309-non-reasoning: $1.25 input and $2.50 output. Cached input
($0.20) is not assumed. An unknown model id is reported as unpriced.
The documented aliases grok-4.20-non-reasoning and
grok-4.20-non-reasoning-latest use the same rates.
"""

from __future__ import annotations

from dataclasses import dataclass

# (input USD per 1M tokens, output USD per 1M tokens)
GROK_PRICES = {
    "grok-4.20-0309-non-reasoning": (1.25, 2.50),
    "grok-4.20-non-reasoning": (1.25, 2.50),
    "grok-4.20-non-reasoning-latest": (1.25, 2.50),
}


def price_tokens(model_id: str, input_tokens: int, output_tokens: int) -> float | None:
    rates = GROK_PRICES.get(model_id)
    if rates is None:
        return None
    input_rate, output_rate = rates
    return (input_tokens / 1_000_000) * input_rate + (output_tokens / 1_000_000) * output_rate


@dataclass
class CostReport:
    pass1_model: str
    pass2_model: str
    pass1_input_tokens: int = 0
    pass1_output_tokens: int = 0
    pass2_input_tokens: int = 0
    pass2_output_tokens: int = 0

    def add_pass1(self, input_tokens: int, output_tokens: int) -> None:
        self.pass1_input_tokens += input_tokens
        self.pass1_output_tokens += output_tokens

    def add_pass2(self, input_tokens: int, output_tokens: int) -> None:
        self.pass2_input_tokens += input_tokens
        self.pass2_output_tokens += output_tokens

    @property
    def pass1_usd(self) -> float | None:
        return price_tokens(self.pass1_model, self.pass1_input_tokens, self.pass1_output_tokens)

    @property
    def pass2_usd(self) -> float | None:
        return price_tokens(self.pass2_model, self.pass2_input_tokens, self.pass2_output_tokens)

    @property
    def total_usd(self) -> float | None:
        first, second = self.pass1_usd, self.pass2_usd
        if first is None or second is None:
            return None
        return first + second

    def log_line(self) -> str:
        return (
            f"estimated_cost_usd={_money(self.total_usd)} "
            f"pass1_model={self.pass1_model} "
            f"pass1_input_tokens={self.pass1_input_tokens} "
            f"pass1_output_tokens={self.pass1_output_tokens} "
            f"pass1_usd={_money(self.pass1_usd)} "
            f"pass2_model={self.pass2_model} "
            f"pass2_input_tokens={self.pass2_input_tokens} "
            f"pass2_output_tokens={self.pass2_output_tokens} "
            f"pass2_usd={_money(self.pass2_usd)}"
        )


def _money(value: float | None) -> str:
    if value is None:
        return "unpriced"
    return f"{value:.6f}"
