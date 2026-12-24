"""Run the corrected production placement and optionally its real opaque still.

Use the pinned Blender runtime and a separate output directory; this script
never replaces an original room or starts a benchmark campaign.
"""
import argparse,json,random,sys,faulthandler
from pathlib import Path
import bpy
from mathutils import Vector
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'modules')]
from modules import render
from modules.color_sampling import srgb_to_linear
from modules.mesh_collision import MeshCache
from serverless.benchmark.capture_model import snapshot

class LayoutCaptured(Exception): pass

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seed',type=int,required=True)
    p.add_argument('--still',type=Path)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:])
    if a.output.exists() or (a.still and a.still.exists()):
        raise FileExistsError('Choose new smoke outputs, never overwrite data.')
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(line_buffering=True)
    faulthandler.enable()
    faulthandler.dump_traceback_later(120, repeat=True)
    print('Starting actual production layout:',a.input.name,flush=True)
    source=json.loads(a.input.read_text(encoding='utf-8'))
    original=render.place_room_entrance
    def finalize(inputs):
        print('Starting entrance geometry after support and facing',flush=True)
        result=original(inputs)
        assignments=render.validate_final_facing(inputs)
        conflicts=render._mesh_layout_conflicts(inputs,MeshCache(),mounted=True)
        if conflicts: raise RuntimeError('Final actual mesh conflicts: '+repr(conflicts))
        print('Final exact geometry verified',flush=True)
        data=snapshot(inputs,'final',False,False)
        data['pairAssignments']=assignments
        data['seed']=a.seed
        data['input']=a.input.name
        data['meshConflictCount']=len(conflicts)
        # The image is rendered by the same all-opaque production entrypoint.
        if a.still:
            params={k:v for k,v in source.items() if k.isupper()}
            colors={row['asset_name'] if 'asset_name' in row else key.lower():Vector(srgb_to_linear(row['color'])) for key,row in dict(inputs,**params).items()}
            lights,lamp,window=render.add_light_to_lamps_and_windows()
            bpy.context.scene.render.engine='BLENDER_EEVEE'
            bpy.data.cameras['Camera'].type='ORTHO'
            render.apply_colors_to_objects(colors)
            bpy.context.view_layer.update()
            bpy.context.scene.render.resolution_x=800
            bpy.context.scene.render.resolution_y=600
            bpy.context.scene.render.resolution_percentage=100
            render.take_opaque_snapshot_from_above(str(a.still), [row['asset_name'] for row in inputs.values()],colors,lights,lamp,window)
            if not a.still.is_file(): raise RuntimeError('Still was not produced')
        a.output.write_text(json.dumps(data,indent=2),encoding='utf-8')
        raise LayoutCaptured()
    render.place_room_entrance=finalize
    random.seed(a.seed)
    try:render.visualize(source)
    except LayoutCaptured:pass
    faulthandler.cancel_dump_traceback_later()
    if not a.output.is_file():raise RuntimeError('No valid corrected layout was captured')

if __name__=='__main__':main()
