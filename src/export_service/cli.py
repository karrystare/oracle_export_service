"""The `export-service` command (and `run.bat`): start the service, or reset the Local Admin's password."""

import argparse
import sys

COMMANDS = {
    "serve": "start the service (the default)",
    "reset-admin-password": "give the Local Admin a one-time password, for when theirs is forgotten",
}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="run.bat", description="Oracle Export Service.",
        epilog="Commands: " + "; ".join(f"{name}: {meaning}" for name, meaning in COMMANDS.items()) + ".")
    parser.add_argument("command", nargs="?", default="serve", choices=list(COMMANDS), metavar="command",
                        help=", ".join(COMMANDS))
    command = parser.parse_args(argv).command

    from export_service.adapters.runtime.environment import RuntimePaths, force_temp_dir
    from export_service.config import SettingsInvalid, load_settings

    try:
        settings = load_settings()
    except SettingsInvalid as problems:
        raise SystemExit(
            "Can't start: settings are missing or invalid. Set them in .env in the app folder "
            f"(copy .env.example to start):\n\n{problems}"
        ) from None
    # Point temp at var\tmp before importing anything that might cache the system temp path.
    paths = RuntimePaths.under(settings.var_dir)
    paths.tmp_dir.mkdir(parents=True, exist_ok=True)
    force_temp_dir(paths.tmp_dir)

    if command == "reset-admin-password":
        sys.exit(_reset_admin_password(settings))
    _serve(settings)


def _serve(settings) -> None:
    import uvicorn

    from export_service.config import uvicorn_options
    from export_service.main import create_app

    uvicorn.run(create_app(settings), **uvicorn_options(settings))


def _reset_admin_password(settings) -> int:
    """Works whether or not the service is running: it only writes the Local Admin's row in SQLite."""
    from export_service.container import build_container
    from export_service.services.auth import LocalAdminMissing

    container = build_container(settings)
    container.database.initialise()
    try:
        one_time = container.auth.reset_local_admin_password()
    except LocalAdminMissing as missing:
        print(f"Can't reset the password. {missing}", file=sys.stderr)
        return 1
    print(f'The Local Admin\'s password is reset. Log in as "{settings.local_admin_username}" with this one-time '
          "password; you'll be asked to choose a new one straight away:\n\n"
          f"    {one_time}\n\n"
          "It's shown only this once and isn't stored anywhere. The reset is in the Audit Log.")
    return 0
