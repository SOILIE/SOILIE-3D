import unittest
from unittest import mock
import numpy as np
import pandas as pd
from PIL import Image
from modules import prepare_data as prep
from modules.color_sampling import annotated_pixel_histogram, draw_rgb, srgb_to_linear, CompactColorPalette
from modules.facing import pair_headings, cardinal, heading_error


class CorrectedSampling(unittest.TestCase):
    def _duplicates(self, repeated):
        objects = ['table', 'lamp', 'chair', 'chair']
        frame = pd.DataFrame([
            ['table','lamp','chair',1.,1.,1.,90.,90.,90.],
            ['table','lamp','chair',1.,2.,1.,90.,90.,90.]], columns=prep.TRIPLET_COLUMNS)
        calls = []
        def choice(options):
            if isinstance(options[0], tuple) and len(options[0]) == 7:
                calls.append(tuple(options))
                return options[0] if repeated or len(calls)==1 else options[1]
            return options[0]
        sizes = {n:[1.,'medium'] for n in prep.suffix_duplicates(objects)}
        with mock.patch.object(prep.pd,'read_csv',side_effect=[frame,pd.DataFrame()]), mock.patch.object(prep,'loadObjectSizes',return_value=sizes), mock.patch.object(prep,'retrieve_realistic_object_color',return_value=(1,2,3)), mock.patch.object(prep.random,'choice',side_effect=choice):
            result,_ = prep.calculateCoords(objects)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0],calls[1]) # same complete two-row population
        self.assertEqual(len(calls[0]),2)
        a = np.asarray(result['chair']['coords']); b=np.asarray(result['chair.1']['coords'])
        self.assertEqual(bool(np.allclose(a,b)),repeated)

    def test_duplicate_partner_independent_draws(self):
        self._duplicates(False)

    def test_duplicate_partner_may_redraw_same_sample(self):
        self._duplicates(True)

    def test_anchor_mean_preserves_each_sampled_metric_distance(self):
        objects = ['table', 'lamp', 'chair', 'chair']
        frame = pd.DataFrame([
            ['table','lamp','chair',1.,3.,5.,90.,90.,90.],
            ['table','lamp','chair',3.,4.,7.,90.,90.,90.]], columns=prep.TRIPLET_COLUMNS)
        draws = []
        def choose(options):
            if isinstance(options[0], tuple) and len(options[0]) == 7:
                result = options[len(draws)]
                draws.append(result)
                return result
            return options[0]
        sizes = {n:[1.,'medium'] for n in prep.suffix_duplicates(objects)}
        with mock.patch.object(prep.pd,'read_csv',side_effect=[frame,pd.DataFrame()]), mock.patch.object(prep,'loadObjectSizes',return_value=sizes), mock.patch.object(prep,'retrieve_realistic_object_color',return_value=(1,2,3)), mock.patch.object(prep.random,'choice',side_effect=choose), mock.patch.object(prep,'reconstruct_triplet_coordinates',wraps=prep.reconstruct_triplet_coordinates) as reconstruct:
            result,_ = prep.calculateCoords(objects)
        self.assertEqual([call.args[:3] for call in reconstruct.call_args_list],[(2.,3.,5.),(2.,4.,7.)])
        a=np.asarray(result['table']['coords'])
        self.assertAlmostEqual(np.linalg.norm(np.asarray(result['lamp']['coords'])-a),2.)
        self.assertAlmostEqual(np.linalg.norm(np.asarray(result['chair']['coords'])-a),3.)
        self.assertAlmostEqual(np.linalg.norm(np.asarray(result['chair.1']['coords'])-a),4.)

    def test_pixel_histogram_includes_black_white_and_rare_and_no_overlap_double_count(self):
        image=Image.new('RGB',(4,2)); image.putdata([(0,0,0),(255,255,255),(11,23,40),(9,8,7),(0,0,0),(255,255,255),(11,23,40),(9,8,7)])
        a=[(0,0),(2,0),(2,1),(0,1)]
        b=[(2,0),(3,0),(3,1),(2,1)]
        rows=annotated_pixel_histogram(image,{'chair':('chair',[a,a]),'table':('table',[b])})
        self.assertEqual(rows,[{'object_name':'chair','R':0,'G':0,'B':0,'count':2}, {'object_name':'chair','R':255,'G':255,'B':255,'count':2}, {'object_name':'table','R':9,'G':8,'B':7,'count':2}])

    def test_compact_palette_exact_weighted_ranks_and_fallback(self):
        from collections import Counter
        palette=CompactColorPalette(['chair','table','wall'],np.array([0,2,3,4],dtype=np.uint64),
            np.array([0,0xffffff,0x050607,0x0a0a0a],dtype=np.uint32),
            np.array([2,7,1,999],dtype=np.uint64))
        rng=mock.Mock()
        rng.randrange.side_effect=range(9)
        self.assertEqual(Counter(palette.draw('chair',rng)[0] for _ in range(9)),{(0,0,0):2,(255,255,255):7})
        rng.randrange.side_effect=range(10)
        self.assertEqual(Counter(palette.draw('lamp',rng)[0] for _ in range(10)),{(0,0,0):2,(255,255,255):7,(5,6,7):1})
        self.assertEqual(palette.draw('camera',rng),((255,255,255),'not-a-rendered-object'))

    def test_packing_preserves_counts_and_binds_source_receipt(self):
        import hashlib, json, sqlite3, tempfile
        from pathlib import Path
        from scripts.pack_observed_rgb import pack
        from modules.color_sampling import compact_palette_if_present
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            db=sqlite3.connect(root/'exact-rgb.sqlite')
            db.execute('CREATE TABLE pixel(category TEXT,rgb INTEGER,count INTEGER)')
            db.executemany('INSERT INTO pixel VALUES (?,?,?)',[('TV',0x010203,2),('tv',0x010203,5)])
            db.execute('CREATE TABLE frame(identity TEXT,count INTEGER)')
            db.execute("INSERT INTO frame VALUES('original',7)")
            db.commit(); db.close()
            csv=root/'object_colors.csv'
            csv.write_text('object_name,R,G,B,count\nTV,1,2,3,2\ntv,1,2,3,5\n',encoding='utf-8')
            (root/'palette-receipt.json').write_text(json.dumps({'frameCount':1,'pixels':7,'categories':2,'sha256':hashlib.sha256(csv.read_bytes()).hexdigest()}))
            packed=root/'object_colors.npz'
            proof=pack(root,packed,expected_frames=1)
            self.assertEqual(proof['packedRows'],1)
            palette=compact_palette_if_present(packed)
            self.assertEqual(palette.totals,[7])
            self.assertEqual(palette.draw('TV')[0],(1,2,3))
            csv.write_text('changed source',encoding='utf-8')
            with self.assertRaises(ValueError): compact_palette_if_present(packed)

    def test_color_weights_and_missing_category(self):
        data=pd.DataFrame([('chair',0,0,0,2),('chair',255,255,255,7),('wall',10,10,10,999),('table',5,6,7,1)],columns=['object_name','R','G','B','count'])
        rng=mock.Mock();rng.choices.return_value=[1]
        self.assertEqual(draw_rgb(data,'chair',rng),((255,255,255),'observed-category-pixels'))
        self.assertEqual(rng.choices.call_args.kwargs['weights'],[2.,7.])
        rng.choices.return_value=[2]
        self.assertEqual(draw_rgb(data,'lamp',rng),((5,6,7),'pooled-nonarchitectural-pixels'))
        self.assertEqual(rng.choices.call_args.kwargs['weights'],[2.,7.,1.])
        self.assertEqual(draw_rgb(data,'camera',rng),((255,255,255),'not-a-rendered-object'))
        self.assertAlmostEqual(srgb_to_linear((128,0,255))[0],0.2158605,places=6)
        self.assertEqual(srgb_to_linear((0,255,0)),(0.,1.,0.))


class CorrectedFacing(unittest.TestCase):
    def test_each_chair_has_nearest_own_target_and_no_shared_name_index(self):
        c={'chair':(0,0),'chair.1':(8,0),'table':(0,2),'dining_table':(9,0)}
        d={k:0 for k in c}; h,p=pair_headings(c,d)
        self.assertEqual(p,{'chair':'table','chair.1':'dining_table'})
        self.assertEqual((h['chair'],h['chair.1']),(90,0))
        h2,p2=pair_headings(dict(reversed(list(c.items()))),d)
        self.assertEqual((h,p),(h2,p2))

    def test_pair_rotation_preserves_sampled_centre_with_offset_origin(self):
        import ast, math
        from pathlib import Path
        from types import SimpleNamespace as NS
        root=Path(__file__).resolve().parents[1]
        tree=ast.parse((root/'modules/render.py').read_text(encoding='utf8'))
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='rotate_object_pairs')
        def centroid(obj):
            angle=obj.rotation_euler.z
            return NS(x=obj.location.x+math.cos(angle)*.2-math.sin(angle)*.1,
                      y=obj.location.y+math.sin(angle)*.2+math.cos(angle)*.1)
        objects={'chair':NS(name='chair_0001',location=NS(x=1.,y=2.),rotation_euler=NS(z=0.)),
                 'chair.1':NS(name='chair_0001.001',location=NS(x=3.,y=4.),rotation_euler=NS(z=0.))}
        centers={k:(centroid(o).x,centroid(o).y) for k,o in objects.items()}
        env={'degrees':math.degrees,'radians':math.radians,'get_centroid':centroid,
             '_pair_plan':lambda x:(({'chair':90,'chair.1':270},{}),centers),
             'bpy':NS(context=NS(view_layer=NS(update=lambda:None)),ops=NS(object=NS(select_all=lambda **kw:None)))}
        exec(compile(ast.Module(body=[function],type_ignores=[]),'<fixture>','exec'),env)
        env['rotate_object_pairs']({k:{'blender_obj':o} for k,o in objects.items()},{})
        for k,o in objects.items():
            self.assertAlmostEqual(centroid(o).x,centers[k][0]); self.assertAlmostEqual(centroid(o).y,centers[k][1])

    def test_near_diagonal_cardinal_is_stable_below_contact_tolerance(self):
        self.assertEqual(cardinal((0,0),(1,1+2e-7)),0)
        self.assertEqual(cardinal((0,0),(1+2e-7,1)),0)
        self.assertEqual(cardinal((0,0),(1,1+2e-5)),90)
        self.assertEqual(cardinal((0,0),(-1,-1-2e-7)),180)

    def test_recompute_after_motion_and_mutual_dedicated_pair(self):
        c={'sofa':(0,0),'table':(0,1),'chair':(5,0),'desk':(5,2),'chair.1':(5,3)}
        h,p=pair_headings(c,{k:0 for k in c})
        self.assertEqual(h['sofa'],90); self.assertEqual(p['desk'],'chair.1')
        c['table']=(3,0)
        new,_=pair_headings(c,h)
        self.assertEqual(new['sofa'],0)
        self.assertEqual(heading_error(h['sofa'],new['sofa']),90)
        self.assertEqual(cardinal((1,1),(1,1)),None)

if __name__ == '__main__': unittest.main()
