"""Turns matches into model input. Training only: needs the `train` extra (torch)."""

from collections.abc import Iterable

import torch
from torch import Tensor

# (champions on team A, champions on team B) at each point a recommendation can be asked for.
# Team A is the team being advised, and its count includes the champion being considered.
# The first five are the blue side's picks in draft order, the last five are the red side's.
DRAFT_STATES = torch.tensor([
    (1, 0), (2, 2), (3, 2), (4, 4), (5, 4),
    (1, 1), (2, 1), (3, 3), (4, 3), (5, 5),
])


def build_champ_index(champ_ids: Iterable[int]) -> dict[int, int]:
    """Returns champ_id -> position in the model's input. Riot's ids have gaps (they run
    past 900 for ~170 champions), so they can't be used as positions directly."""
    return {champ_id: i for i, champ_id in enumerate(sorted(champ_ids))}


def matches_to_tensors(
    matches: list[tuple[str, bool, list[int], list[int]]],
    champ_index: dict[int, int],
) -> tuple[Tensor, Tensor, Tensor]:
    """matches: rows from queries.get_training_matches().
    Returns (blue, red, blue_win): champion positions of shape (N, 5) per team, and 1.0/0.0
    labels of shape (N,). A champion missing from `champ_index` becomes the "nobody"
    position, len(champ_index)."""
    nobody = len(champ_index)
    blue = torch.tensor([[champ_index.get(c, nobody) for c in row[2]] for row in matches])
    red = torch.tensor([[champ_index.get(c, nobody) for c in row[3]] for row in matches])
    blue_win = torch.tensor([float(row[1]) for row in matches])
    return blue, red, blue_win


def assign_random_sides(
    blue: Tensor, red: Tensor, blue_win: Tensor, generator: torch.Generator
) -> tuple[Tensor, Tensor, Tensor]:
    """Randomly makes blue or red team A in each game. Returns (team_a, team_b, a_win)."""
    swap = torch.rand(len(blue), generator=generator) < 0.5
    team_a = torch.where(swap[:, None], red, blue)
    team_b = torch.where(swap[:, None], blue, red)
    a_win = torch.where(swap, 1 - blue_win, blue_win)
    return team_a, team_b, a_win


def mask_to_draft_states(
    blue: Tensor, red: Tensor, blue_win: Tensor, nobody: int, generator: torch.Generator
) -> tuple[Tensor, Tensor, Tensor]:
    """Turns each finished game into a random moment of a draft: picks which side is team A,
    picks a draft state, and replaces the champions not yet drafted with `nobody`.
    Returns (team_a, team_b, a_win), shaped like the inputs."""
    team_a, team_b, a_win = assign_random_sides(blue, red, blue_win, generator)

    states = DRAFT_STATES[torch.randint(len(DRAFT_STATES), (len(blue),), generator=generator)]
    team_a = _keep_random(team_a, states[:, 0], nobody, generator)
    team_b = _keep_random(team_b, states[:, 1], nobody, generator)
    return team_a, team_b, a_win


def _keep_random(team: Tensor, counts: Tensor, nobody: int, generator: torch.Generator) -> Tensor:
    """Keeps a random counts[i] of the five champions in row i; the rest become `nobody`."""
    # argsort of random numbers is a random ordering of 0-4 in each row, so exactly
    # counts[i] of its entries are below counts[i]
    order = torch.rand(team.shape, generator=generator).argsort(dim=1)
    return torch.where(order < counts[:, None], team, nobody)


def multi_hot(team: Tensor, n_champs: int) -> Tensor:
    """(N, 5) champion positions -> (N, n_champs) floats: 1.0 where the champion is on the team."""
    # one extra column catches "nobody", then gets dropped
    hot = torch.zeros(len(team), n_champs + 1)
    hot.scatter_(1, team, 1.0)
    return hot[:, :n_champs]
