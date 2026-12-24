import unittest
from serverless.cloud_benchmark.visual_shard import validate_download
from serverless.cloud_benchmark.r2_direct_contract import R2_HOST,R2_BUCKET,PREFIX

class ShardContractTests(unittest.TestCase):
    def test_download_is_exact_presigned_checkpoint(self):
        req={'roomType':'bedroom','seed':123}
        key=f'{PREFIX}/attempts/'+('a'*64)+'/soilie-bedroom-123/'+('b'*32)+'.zip'
        url=f'https://{R2_HOST}/{R2_BUCKET}/{key}?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=abc&X-Amz-SignedHeaders=host&X-Amz-Expires=1200'
        d={'key':key,'url':url,'sha256':'c'*64,'bytes':100}
        self.assertEqual(validate_download(d,req),key)
        for bad in (url.replace(R2_HOST,'example.com'),url.replace('/'+key,'/wrong'),url.replace('Expires=1200','Expires=1201')):
            with self.assertRaises(ValueError):validate_download({**d,'url':bad},req)
