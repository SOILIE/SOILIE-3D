import unittest
from serverless.cloud_benchmark.r2_direct_campaign import terminal_model_failure

class FailureTests(unittest.TestCase):
    def test_only_native_terminal_model_constraint(self):
        for reason in ('Final instance-facing constraint not satisfied: chair -> dining_table','No verified mesh-clear placement for a and b','Mesh-facing solver exhausted its finite correction budget'):
            self.assertEqual(terminal_model_failure({'status':'failed','errorCode':'GENERATION_FAILED','errorTrace':'Traceback\nRuntimeError: '+reason}),reason)
    def test_unknown_infrastructure_and_success_not_classified(self):
        for row in ({'status':'failed','errorCode':'TIMEOUT','errorTrace':'RuntimeError: No verified mesh-clear placement for a and b'}, {'status':'failed','errorCode':'GENERATION_FAILED','errorTrace':'RuntimeError: unexpected IOError'}, {'status':'complete','errorCode':'GENERATION_FAILED','errorTrace':'RuntimeError: No verified mesh-clear placement for a and b'}, {'status':'failed','error':'Lambda function error'}):
            self.assertIsNone(terminal_model_failure(row))
