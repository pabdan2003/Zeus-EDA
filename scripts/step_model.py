"""Linux package helper for converting a STEP model with its bundled Python."""

import json
from pathlib import Path
import sys

from nodalab.pcb_model import import_step

if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        import cascadio
        import trimesh
        assert callable(cascadio.step_to_glb) and callable(trimesh.load_scene)
        sys.exit(0)
    try:
        model = import_step(sys.argv[1], use_helper=False)
        Path(sys.argv[2]).write_text(json.dumps(model.to_dict()), encoding='utf-8')
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
