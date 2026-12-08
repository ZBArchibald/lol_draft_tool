"""Trains the draft win-probability model and stores it in the `models` table.
Needs the `train` extra (torch)."""

import copy
import logging
import math
from collections import Counter

import torch
from torch import Tensor, nn

from backend.db.queries import champion_dictionary_from_db, get_training_matches, insert_model
from backend.ml.features import (
    assign_random_sides,
    build_champ_index,
    mask_to_draft_states,
    matches_to_tensors,
    multi_hot,
)
from backend.ml.model import SymmetricWinModel, WinProbability

LOG = logging.getLogger(__name__)

# name -> hidden layer sizes. All are trained every run; the best on validation is stored.
CONFIGS = {
    "logistic_regression": [],
    "mlp_64_32": [64, 32],
    "mlp_128_64_32": [128, 64, 32],
}

SEED = 0
BATCH_SIZE = 512
MAX_EPOCHS = 100
PATIENCE = 5  # stop after this many epochs in a row without a better validation loss
LEARNING_RATE = 1e-3
WEIGHT_DECAY = 1e-4

MIN_EVAL_PATCH_GAMES = 2000
EVAL_FRACTION = 0.2  # share of the evaluation patch used for validation, and again for test

# (team_a, team_b, a_win), teams as (N, 5) champion positions
Games = tuple[Tensor, Tensor, Tensor]


def train_model() -> None:
    matches = get_training_matches()
    champ_index = build_champ_index(champion_dictionary_from_db())
    n_champs = len(champ_index)

    eval_patch = choose_eval_patch([match[0] for match in matches])
    train_idx, val_idx, test_idx = split_matches([match[0] for match in matches], eval_patch)
    LOG.info(
        "Training on %d games; validating on %d and testing on %d from patch %s",
        len(train_idx), len(val_idx), len(test_idx), eval_patch,
    )

    blue, red, blue_win = matches_to_tensors(matches, champ_index)
    train_games = (blue[train_idx], red[train_idx], blue_win[train_idx])
    val_games = (blue[val_idx], red[val_idx], blue_win[val_idx])
    test_games = (blue[test_idx], red[test_idx], blue_win[test_idx])

    # masked once, so every epoch and every config is scored on the same partial drafts
    generator = torch.Generator().manual_seed(SEED)
    val_masked = mask_to_draft_states(*val_games, n_champs, generator)
    test_masked = mask_to_draft_states(*test_games, n_champs, generator)
    test_full = assign_random_sides(*test_games, generator)

    models: dict[str, SymmetricWinModel] = {}
    results: dict[str, dict] = {}
    for name, hidden_sizes in CONFIGS.items():
        model, val_loss, best_epoch = train_config(hidden_sizes, train_games, val_masked, n_champs)
        models[name] = model
        results[name] = {
            "val_log_loss": val_loss,
            "best_epoch": best_epoch,
            "test_masked": evaluate(model, test_masked, n_champs),
            "test_full": evaluate(model, test_full, n_champs),
        }

    # chosen on validation, never on test, so the test numbers stay an honest estimate
    best = min(results, key=lambda name: results[name]["val_log_loss"])
    log_results(results, best)

    insert_model(
        onnx=export_onnx(models[best], n_champs),
        champ_ids=list(champ_index),
        metrics={
            "config": best,
            "eval_patch": eval_patch,
            "train_games": len(train_idx),
            "val_games": len(val_idx),
            "test_games": len(test_idx),
            "results": results,
        },
    )
    LOG.info("Stored model %s", best)


def choose_eval_patch(match_patches: list[str]) -> str:
    """The newest patch, or the one before it while the newest has too few games."""
    games = Counter(match_patches)
    # compare as numbers: as text, "16.9" would sort after "16.10"
    patches = sorted(games, key=lambda patch: [int(part) for part in patch.split(".")], reverse=True)
    if games[patches[0]] < MIN_EVAL_PATCH_GAMES and len(patches) > 1:
        return patches[1]
    return patches[0]


def split_matches(match_patches: list[str], eval_patch: str) -> tuple[Tensor, Tensor, Tensor]:
    """Returns (train, validation, test) row numbers. Validation and test are random games
    from `eval_patch`; its remaining games and every other patch are for training."""
    in_eval_patch = torch.tensor([patch == eval_patch for patch in match_patches])
    eval_rows = in_eval_patch.nonzero().squeeze(1)
    other_rows = (~in_eval_patch).nonzero().squeeze(1)

    generator = torch.Generator().manual_seed(SEED)
    eval_rows = eval_rows[torch.randperm(len(eval_rows), generator=generator)]
    n = int(len(eval_rows) * EVAL_FRACTION)
    return torch.cat([other_rows, eval_rows[2 * n:]]), eval_rows[:n], eval_rows[n:2 * n]


def train_config(
    hidden_sizes: list[int], train_games: Games, val_masked: Games, n_champs: int
) -> tuple[SymmetricWinModel, float, int]:
    """Trains one network with early stopping.
    Returns (model with its best weights, best validation log loss, best epoch)."""
    torch.manual_seed(SEED)  # initial weights and dropout
    generator = torch.Generator().manual_seed(SEED)  # masks and shuffling

    model = SymmetricWinModel(n_champs, hidden_sizes)
    optimizer = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY)
    loss_fn = nn.BCEWithLogitsLoss()

    best_loss, best_epoch, best_weights = math.inf, 0, None
    for epoch in range(1, MAX_EPOCHS + 1):
        model.train()
        # new masks every epoch, so each game is seen as many different partial drafts
        team_a, team_b, a_win = mask_to_draft_states(*train_games, n_champs, generator)
        for batch in torch.randperm(len(a_win), generator=generator).split(BATCH_SIZE):
            logits = model(multi_hot(team_a[batch], n_champs), multi_hot(team_b[batch], n_champs))
            loss = loss_fn(logits, a_win[batch])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()

        val_loss = loss_fn(predict_logits(model, val_masked, n_champs), val_masked[2]).item()
        LOG.info("hidden=%s epoch %d: validation log loss %.4f", hidden_sizes, epoch, val_loss)
        if val_loss < best_loss:
            best_loss, best_epoch = val_loss, epoch
            best_weights = copy.deepcopy(model.state_dict())
        elif epoch - best_epoch >= PATIENCE:
            break

    model.load_state_dict(best_weights)
    return model, best_loss, best_epoch


def predict_logits(model: SymmetricWinModel, games: Games, n_champs: int) -> Tensor:
    model.eval()  # turns dropout off
    with torch.no_grad():
        return model(multi_hot(games[0], n_champs), multi_hot(games[1], n_champs))


def evaluate(model: SymmetricWinModel, games: Games, n_champs: int) -> dict:
    logits = predict_logits(model, games, n_champs)
    a_win = games[2]
    predicted = torch.sigmoid(logits)

    # calibration: sort games by predicted win chance, cut into 10 equal groups, and compare
    # each group's average prediction with how often team A really won
    calibration = [
        {"predicted": predicted[group].mean().item(), "actual": a_win[group].mean().item()}
        for group in predicted.argsort().tensor_split(10)
    ]
    return {
        "log_loss": nn.functional.binary_cross_entropy_with_logits(logits, a_win).item(),
        "accuracy": ((logits > 0) == (a_win == 1)).float().mean().item(),
        "calibration": calibration,
    }


def log_results(results: dict[str, dict], best: str) -> None:
    LOG.info("%-20s %10s %12s %11s %12s %11s", "config", "val loss",
             "masked loss", "masked acc", "full loss", "full acc")
    LOG.info("%-20s %10.4f %12.4f %11.3f %12.4f %11.3f", "always 50%",
             math.log(2), math.log(2), 0.5, math.log(2), 0.5)
    for name, result in results.items():
        masked, full = result["test_masked"], result["test_full"]
        LOG.info("%-20s %10.4f %12.4f %11.3f %12.4f %11.3f", name, result["val_log_loss"],
                 masked["log_loss"], masked["accuracy"], full["log_loss"], full["accuracy"])

    LOG.info("Best on validation: %s. Its calibration on the test set:", best)
    for label in ("test_masked", "test_full"):
        groups = results[best][label]["calibration"]
        LOG.info("%s predicted: %s", label, " ".join(f"{g['predicted']:.3f}" for g in groups))
        LOG.info("%s actual:    %s", label, " ".join(f"{g['actual']:.3f}" for g in groups))


def export_onnx(model: SymmetricWinModel, n_champs: int) -> bytes:
    """The model as ONNX file bytes: float32 inputs `a` and `b` of shape (batch, n_champs),
    output `win_probability` of shape (batch,)."""
    example = torch.zeros(2, n_champs)
    batch = torch.export.Dim("batch")  # any number of drafts per call, not just the example's 2
    program = torch.onnx.export(
        WinProbability(model).eval(),
        (example, example.clone()),
        input_names=["a", "b"],
        output_names=["win_probability"],
        dynamic_shapes={"a": {0: batch}, "b": {0: batch}},
        dynamo=True,
        verbose=False,
    )
    return program.model_proto.SerializeToString()
