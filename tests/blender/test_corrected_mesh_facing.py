"""Focused real Blender regressions for the corrected geometric model."""
from pathlib import Path
import sys, unittest, math
import bpy
from mathutils import Vector
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'modules')]
from modules.mesh_collision import MeshShape, bounds_overlap, intersects, candidate_distance
from modules import render
from modules.facing import heading_error

FACES=((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7))

def boxes(*parts):
    vertices=[];faces=[]
    for center, dims in parts:
        x,y,z=center; a,b,c=(v/2 for v in dims); i=len(vertices)
        vertices+=list(map(Vector,[(x-a,y-b,z-c),(x+a,y-b,z-c),(x+a,y+b,z-c),(x-a,y+b,z-c),(x-a,y-b,z+c),(x+a,y-b,z+c),(x+a,y+b,z+c),(x-a,y+b,z+c)]))
        faces += [tuple(i+v for v in f) for f in FACES]
    return MeshShape(vertices,faces)

class CorrectedMesh(unittest.TestCase):
    def test_translated_component_contains_without_rebuilding_native_tree(self):
        outer=boxes(((0,0,0),(3,3,3)))
        inner=boxes(((0,0,0),(.4,.4,.4)))
        original=outer.components
        translated=outer.translated((8,1,0))
        self.assertIs(translated._translation_source,outer)
        self.assertIs(translated.components[0][1].tree,original[0][1])
        shifted_inner=inner.translated((8,1,0))
        self.assertTrue(intersects(translated,shifted_inner))
        self.assertFalse(intersects(translated,inner))
        self.assertTrue(intersects(translated,shifted_inner,exact=True))

    def test_aabb_overlap_only_does_not_force_separation(self):
        open_space=boxes(((-2,0,0),(1,1,1)),((2,0,0),(1,1,1)))
        in_gap=boxes(((0,0,0),(.4,.4,.4)))
        self.assertTrue(bounds_overlap(open_space,in_gap))
        self.assertFalse(intersects(open_space,in_gap,exact=True))
    def test_closed_containment_and_coincident_surfaces(self):
        outer=boxes(((0,0,0),(2,2,2))); inner=boxes(((0,0,0),(.4,.4,.4)))
        self.assertTrue(intersects(outer,inner,exact=True))
        self.assertTrue(intersects(outer,outer,exact=True))
        touching=boxes(((2,0,0),(2,2,2)))
        self.assertFalse(intersects(outer,touching,exact=True))
    def test_clearance_enters_actual_gap_not_enclosing_box_exit(self):
        fixed=boxes(((-2,0,0),(1,1,1)),((2,0,0),(1,1,1)))
        moving=boxes(((-1.7,0,0),(.4,.4,.4)))
        distance=candidate_distance(moving,fixed,(1,0))
        self.assertIsNotNone(distance)
        self.assertLess(distance,1.5)
        self.assertFalse(intersects(moving.translated((distance,0,0)),fixed,exact=True))
    def test_actual_final_facing_after_mesh_move(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        render.create_walls_and_floor(-5,5,-5,5,0,2.6)
        rows={}
        for identifier, position in [('chair',(0,0,.5)),('chair.1',(2,0,.5)),('table',(0,.25,.5)),('dining_table',(2,.25,.5))]:
            bpy.ops.mesh.primitive_cube_add(size=1, location=position)
            obj=bpy.context.object; obj.name=identifier.replace('.','_')+'_0001'
            rows[identifier]={'blender_obj':obj,'size':{'category':'medium','diameter':1}}
        render.rotate_object_pairs(rows,{})
        render.adjust_overlapping_objects(rows)
        render.validate_final_facing(rows)
        from modules.mesh_collision import MeshCache
        self.assertEqual([],render._mesh_layout_conflicts(rows,MeshCache()))
        self.assertEqual(set(render.validate_final_facing(rows)),{'chair','chair.1'})

if __name__=='__main__':
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CorrectedMesh))
    if not r.wasSuccessful(): raise SystemExit(1)
