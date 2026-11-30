"""Current default entry point. The desktop worker remains available for old adapters."""
import sys
from pathlib import Path

if __name__ == "__main__":
    if sys.argv[1:2] == ["--model-worker"]:
        from pov_shift.model_bridge import model_worker
        _, _, adapter, directory, side, method = sys.argv
        raise SystemExit(model_worker(Path(adapter), Path(directory), side, method))
    from studio.__main__ import main
    raise SystemExit(main())
