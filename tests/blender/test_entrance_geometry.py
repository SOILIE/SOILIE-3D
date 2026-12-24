"""Physical entrance aperture and closed-corner checks in actual Blender."""
from pathlib import Path
import sys,unittest
from unittest.mock import patch
import bpy
from mathutils import Vector
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"modules")]
from modules import render
from modules import entrance_blender

class EntranceGeometryTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete(use_global=False)
        if "soilieEntrance" in bpy.context.scene:del bpy.context.scene["soilieEntrance"]
        render.create_walls_and_floor(-2,2,-2,2,0,2.35)
        render.fit_walls_around_floor()
        bpy.ops.mesh.primitive_cube_add(size=1,location=(-1,0,.5))
        self.cube=bpy.context.object
        self.cube.name="Test furniture"
        self.inputs={"chair":{"blender_obj":self.cube,"size":{"category":"medium","diameter":1}}}

    def test_corner_expansion_covers_wall_thickness_and_recenter(self):
        self.cube.location.x=4
        bpy.context.view_layer.update()
        self.assertTrue(render.expand_room_to_contain_objects(self.inputs))
        x0,x1,y0,y1=render._room_bounds()
        for name in ("Left Wall","Right Wall"):
            bounds=entrance_blender.box(bpy.data.objects[name])
            self.assertLessEqual(bounds[0],x0-.19)
            self.assertGreaterEqual(bounds[1],x1+.19)
        for name in ("Back Wall","Front Wall"):
            bounds=entrance_blender.box(bpy.data.objects[name])
            self.assertLessEqual(bounds[2],y0-.19)
            self.assertGreaterEqual(bounds[3],y1+.19)

    def test_verified_sources_all_make_actual_door_opening(self):
        for variant in entrance_blender.VARIANTS:
            with self.subTest(asset=variant[0]):
                self.setUp()
                before=tuple(self.cube.location)
                with patch.object(entrance_blender,"VARIANTS",(variant,)):
                    result=render.place_room_entrance(self.inputs)
                self.assertEqual(tuple(self.cube.location),before)
                self.assertEqual(result["asset"],variant[0])
                self.assertTrue(any(o.get("soilieEntrance") for o in bpy.context.scene.objects))
                wall=bpy.data.objects[result["wall"]]
                outward=-Vector((*result["inwardNormal"],0))
                center=Vector((*result["center"],1.0))
                start=center+outward*.5
                hit, *_=wall.ray_cast(wall.matrix_world.inverted()@start,
                  wall.matrix_world.inverted().to_3x3()@(-outward),distance=100)
                self.assertFalse(hit,"Wall remained inside the actual doorway aperture")
                start.z=2.2
                hit, *_=wall.ray_cast(wall.matrix_world.inverted()@start,
                  wall.matrix_world.inverted().to_3x3()@(-outward),distance=100)
                self.assertTrue(hit,"Header wall must remain above the opening")

if __name__=="__main__":
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(EntranceGeometryTests))
    if not r.wasSuccessful():raise SystemExit(1)
