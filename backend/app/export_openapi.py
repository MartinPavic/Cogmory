import json
import sys
from pathlib import Path

from app.main import create_app


def main(path: str) -> None:
    schema = create_app().openapi()
    Path(path).write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
