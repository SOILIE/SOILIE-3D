"""Run one native visualization, gating its observed placements before renders."""
import argparse
import importlib.util
import json
from pathlib import Path
import random
import sys
import time

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from serverless.benchmark.capture_model import snapshot


def placement(stage):
    # Match verify_parity's placement-only projection without importing its
    # Python 3.11 campaign runner into Blender 3.6's Python 3.10 runtime.
    observations = {'support', 'frontDirection', 'frontConvention'}
    return {'units': stage['units'], 'room': stage['room'],
            'objects': [{key: value for key, value in obj.items() if key not in observations}
                        for obj in stage['objects']]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--expected', type=Path, required=True)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--seed', type=int, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    if __import__('os').environ.get('SOILIE_ROOM_REQUEST'):
        raise ValueError('Room fit must be disabled')
    sys.path.insert(0, str(Path.cwd() / 'modules'))
    spec = importlib.util.spec_from_file_location('observed_model', 'modules/render.py')
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    expected = json.loads(args.expected.read_text(encoding='utf-8'))
    stages = {}
    observed_inputs = None
    original_overlap = model.adjust_overlapping_objects
    final_hook = "place_room_entrance" if hasattr(model, "place_room_entrance") else "finalize_room_placement"
    original_finalize = getattr(model,final_hook)
    started = time.perf_counter()

    def observe(inputs, stage):
        stages[stage] = snapshot(inputs, stage)
        if stage in expected and placement(stages[stage]) != placement(expected[stage]):
            raise ValueError('Frozen placement differs at ' + stage)

    def overlap(inputs):
        nonlocal observed_inputs
        observed_inputs = inputs
        observe(inputs, 'beforeSeparation')
        result = original_overlap(inputs)
        observe(inputs, 'afterSeparation')
        return result

    def finalize(*values, **kwargs):
        result = original_finalize(*values, **kwargs)
        if observed_inputs is None:
            raise ValueError('No observed pre-separation inputs')
        observe(observed_inputs, 'final')
        args.capture.write_text(json.dumps({
            'stages': stages, 'preRenderSeconds': time.perf_counter() - started,
            'blenderVersion': bpy.app.version_string,
            'comparedStages': sorted(expected),
        }), encoding='utf-8')
        return result

    model.adjust_overlapping_objects = overlap
    setattr(model,final_hook,finalize)
    random.seed(args.seed)
    model.visualize(json.loads(args.input.read_text(encoding='utf-8')))


if __name__ == '__main__':
    main()
