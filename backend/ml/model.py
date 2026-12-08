"""The draft win-probability network. Training only: needs the `train` extra (torch)."""

import torch
from torch import Tensor, nn


class TeamMLP(nn.Module):
    """h(first, second): one unbounded score for `first` playing against `second`.
    With no hidden layers it is a single linear layer."""

    def __init__(self, n_champs: int, hidden_sizes: list[int], dropout: float = 0.2) -> None:
        super().__init__()
        layers: list[nn.Module] = []
        size = 2 * n_champs
        for hidden_size in hidden_sizes:
            layers += [nn.Linear(size, hidden_size), nn.ReLU(), nn.Dropout(dropout)]
            size = hidden_size
        layers.append(nn.Linear(size, 1))
        self.layers = nn.Sequential(*layers)

    def forward(self, first: Tensor, second: Tensor) -> Tensor:
        return self.layers(torch.cat([first, second], dim=1)).squeeze(1)


class SymmetricWinModel(nn.Module):
    """Logit of P(team A beats team B), as h(A, B) - h(B, A). Swapping the teams flips the
    sign, so P(A beats B) + P(B beats A) = 1 always holds instead of having to be learned.
    With hidden_sizes=[] this is exactly logistic regression with one weight per champion."""

    def __init__(self, n_champs: int, hidden_sizes: list[int]) -> None:
        super().__init__()
        self.h = TeamMLP(n_champs, hidden_sizes)

    def forward(self, a: Tensor, b: Tensor) -> Tensor:
        return self.h(a, b) - self.h(b, a)


class WinProbability(nn.Module):
    """Wraps a trained model for export, so the served graph outputs a probability.
    Training uses the raw logit because BCEWithLogitsLoss applies the sigmoid itself."""

    def __init__(self, model: SymmetricWinModel) -> None:
        super().__init__()
        self.model = model

    def forward(self, a: Tensor, b: Tensor) -> Tensor:
        return torch.sigmoid(self.model(a, b))
