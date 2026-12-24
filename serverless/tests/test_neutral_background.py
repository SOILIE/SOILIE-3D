"""Study presentation tests use synthetic scenes, not archived study outputs."""
from copy import deepcopy
from xml.etree import ElementTree as ET
import unittest
from serverless.tests.test_nightstand_review import scenes
from serverless.benchmark.stimuli import diagram
from serverless.benchmark.review_annotations import DARK_PRESENTATION_VERSION, PRESENTATION_VERSION, FRONT_LEGEND
from serverless.benchmark.functional_evidence import task_evidence
from modules.neutral_background import BACKGROUND_HEX
from scripts.recollect_observed_rgb import regions_for_frame

class NeutralBackgroundTests(unittest.TestCase):
    def test_all_models_get_same_background_and_front_evidence(self):
        for scene in scenes():
            original=deepcopy(scene)
            historic=diagram(scene,numbered=True,clear_fronts=True,annotation_version=PRESENTATION_VERSION)
            dark=diagram(scene,numbered=True,clear_fronts=True,annotation_version=DARK_PRESENTATION_VERSION)
            self.assertEqual(ET.fromstring(historic)[0].get("fill"),"#f2f4f6")
            self.assertEqual(ET.fromstring(dark)[0].get("fill"),BACKGROUND_HEX)
            self.assertIn(FRONT_LEGEND,dark)
            self.assertEqual(task_evidence(scene,"orientation",annotation_version=PRESENTATION_VERSION),
                             task_evidence(scene,"orientation",annotation_version=DARK_PRESENTATION_VERSION))
            self.assertEqual(scene,original)

    def test_source_instance_union_preserves_distinct_objects_and_origin(self):
        polygon={"x":[1,2,2],"y":[1,1,2]}
        annotation={"objects":[{"name":"chair: 1"},{"name":"chair: 2"}],
                    "frames":[{"polygon":[dict(polygon,object=0),dict(polygon,object=0),dict(polygon,object=1)]}]}
        regions=regions_for_frame(annotation,0,1)
        self.assertEqual(regions[("chair","1")],("chair",[[(0,0),(1,0),(1,1)]]*2))
        self.assertEqual(regions[("chair","2")],("chair",[[(0,0),(1,0),(1,1)]]))
