import sys

from backend.core.logging_config import setup_logging

from backend.db.schema import initialize_database
from backend.pipeline.ingest_and_process_matches import sync_all_ladder_matches
from backend.pipeline.patch_maintenance import run_daily_maintenance
from backend.pipeline.update_ladder import update_ladder

USAGE = "usage: ldt {init-db,daily-maintenance,update-ladder,run-match-sync,train-model}"


def main() -> None:
    args = sys.argv[1:]
    if not args:
        # sys.exit with a string prints it to stderr and exits with status 1
        sys.exit(USAGE)

    setup_logging()

    match args[0]:
        case "init-db":
            initialize_database()

        case "daily-maintenance":
            run_daily_maintenance()

        case "update-ladder":
            update_ladder()

        case "run-match-sync":
            sync_all_ladder_matches()

        case "train-model":
            # imported here because it needs torch, which only the `train` extra installs;
            # the other commands have to work without it
            from backend.ml.train import train_model

            train_model()

        case _:
            # without this, a typo'd command would exit 0 having done nothing,
            # which shows up as a green-but-empty GitHub Actions run
            sys.exit(f"ldt: unknown command '{args[0]}'\n{USAGE}")

    return
