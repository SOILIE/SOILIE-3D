import unittest
from modules.entrance import choose_entrance, blocked_area

class EntranceTests(unittest.TestCase):
    def test_maximum_clearance_uses_footprints_not_centers(self):
        room=(0,5,0,4)
        furniture=[(0,.9,0,4),(1,4,0,1),(1,4,3,4)]
        result=choose_entrance(room,furniture)
        self.assertEqual(result["wall"],"Front Wall")
        self.assertEqual(result["approachStatus"],"clear-box-envelope")
        self.assertGreaterEqual(result["clearanceM"],0)

    def test_obstructed_tiny_space_is_not_falsely_clear(self):
        r=choose_entrance((0,2,0,2),[(0,2,0,2)])
        self.assertEqual(r["approachStatus"],"partly-obstructed")
        self.assertGreater(r["blockedAreaM2"],0)
        self.assertEqual(r["widthM"],.9)

    def test_mounted_windows_are_not_cut(self):
        r=choose_entrance((0,5,0,4),[],[(4.8,5.2,0,4)])
        self.assertNotEqual(r["wall"],"Front Wall")

    def test_overlap_is_union_not_double_counted(self):
        self.assertEqual(blocked_area((0,2,0,2),[(0,1,0,2),(0,1,0,2)]),2)

if __name__=="__main__":unittest.main()
