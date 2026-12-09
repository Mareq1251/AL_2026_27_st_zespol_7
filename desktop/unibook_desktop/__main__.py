"""Uruchomienie: python -m unibook_desktop (z katalogu desktop)."""

import sys


def main() -> int:
    try:
        import PyQt6.QtWidgets  # noqa: F401
    except ImportError:
        print("Brak biblioteki PyQt6. W katalogu desktop wykonaj:\n"
              "    python -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    from .ui.aplikacja import uruchom

    return uruchom(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
