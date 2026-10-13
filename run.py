"""Launch the Felinema desktop window from the complete source checkout."""
from desktop.app import main

if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    raise SystemExit(main())
