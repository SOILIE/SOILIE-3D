import unittest

from serverless.benchmark.support_policy import gap_eligible, native_mount


class SupportPolicyTests(unittest.TestCase):
    def test_explicit_attachment_and_labels_not_position_or_generic_category(self):
        for label in ('ceiling-light', 'wall mounted tv', 'wall_shelf', 'wall art',
                      'pendant light', 'wall-mounted cabinet', 'ceiling-mounted projector'):
            self.assertFalse(gap_eligible({'label':label}))
        for label in ('tv', 'television', 'shelf', 'lamp'):
            self.assertTrue(gap_eligible({'label':label, 'supportEligible':False,
                                         'center':[0,0,10]}))
            self.assertFalse(gap_eligible({'label':label, 'supportMount':'wall'}))
        self.assertFalse(gap_eligible({'label':'shelf', 'relations':[
            {'relation':{'parent_tags':['Subpart(wall)']}}]}))

    def test_native_relation_matches_existing_support_precedence(self):
        record = {'relations':[{'relation':{'parent_tags':['Subpart(wall)']}}]}
        self.assertEqual('wall', native_mount(record))
        record['relations'][0]['relation']['parent_tags'].append('Subpart(support)')
        self.assertIsNone(native_mount(record))
        record['tags'] = ['Semantics(ceiling-light)']
        self.assertEqual('ceiling', native_mount(record))
