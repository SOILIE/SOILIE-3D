import unittest
from unittest.mock import MagicMock
from serverless.cloud_benchmark.r2_direct_contract import R2_HOST,R2_BUCKET,PREFIX,validate_upload,upload_exact
from serverless.cloud_benchmark.r2_direct_campaign import tasks_for,CONCURRENCY,BUDGET,INFRA_RESERVE
from serverless.cloud_benchmark.authoritative import allocation

class DirectCampaignTests(unittest.TestCase):
    def test_fixed_direct_half_of_mixed_cohort_is_disjoint(self):
        full=allocation();cloud=tasks_for('authoritative');local=[r for r in full if r['platform']=='local']
        self.assertEqual(len(cloud),5000);self.assertEqual(len(local),5000)
        self.assertFalse({r['request']['seed'] for r in cloud}&{r['request']['seed'] for r in local})
        self.assertEqual(len(tasks_for('pilot')),120);self.assertEqual(len(tasks_for('qualification')),4)
        self.assertEqual(CONCURRENCY,6);self.assertEqual(BUDGET-INFRA_RESERVE,24)

    def test_exact_write_only_host_path_and_headers(self):
        request={'roomType':'bedroom','seed':123};key=f'{PREFIX}/attempts/'+('a'*64)+'/soilie-bedroom-123/'+('b'*32)+'.json'
        url=f'https://{R2_HOST}/{R2_BUCKET}/{key}?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=abc&X-Amz-SignedHeaders=content-type%3Bhost%3Bif-none-match&X-Amz-Expires=1200'
        upload={'key':key,'url':url};self.assertEqual(validate_upload(upload,request),key)
        for altered in [url.replace(R2_HOST,'example.com'),url.replace('/'+key,'/wrong'),url.replace('1200','1201'),url.replace('if-none-match','x-other')]:
            with self.assertRaises(ValueError):validate_upload({'url':altered,'key':key},request)
        opener=MagicMock();opener.open.return_value.__enter__.return_value.status=200
        self.assertEqual(upload_exact(upload,request,b'raw',opener=opener),key)
        sent=opener.open.call_args.args[0];self.assertEqual(sent.method,'PUT');self.assertEqual(sent.data,b'raw');self.assertEqual(sent.get_header('If-none-match'),'*')
