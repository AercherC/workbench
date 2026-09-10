"""Dev launcher for the example server."""
import os

os.environ.setdefault("KAMA_SERVER_PORT", "7437")


def main() -> None:
    print("launching dev server on port", os.environ["KAMA_SERVER_PORT"])


if __name__ == "__main__":
    main()
