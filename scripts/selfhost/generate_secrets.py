"""Generate local-only credentials. Refuse existing directories; no silent rotation."""

import argparse
import os
from pathlib import Path
import secrets


def generate(directory: Path):
    directory.mkdir(mode=0o700)
    for name, size in (("mongo_root", 32), ("mongo_app", 32), ("mongo_key", 64), ("redis_app", 32)):
        path = directory / name
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(size) + "\n")
        # Compose bind-mounted secrets must be readable by nonroot container UIDs.
        # The containing directory blocks access by other host users.
        path.chmod(0o444)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path(".selfhost-secrets"))
    args = parser.parse_args()
    generate(args.directory)
    print("Generated local secrets; values not displayed")
