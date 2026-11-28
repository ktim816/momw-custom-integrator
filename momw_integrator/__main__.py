"""GUI entry point: python3 -m momw_integrator.

The packaging wrappers set PYTHONPATH to the private application directory, so
both top-level packages (gui, momw_integrator) import without a sys.path hack.
"""

from gui.app import main

if __name__ == "__main__":
    main()
