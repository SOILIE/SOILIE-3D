from __future__ import annotations

import json
import os
import unittest
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from serverless.common.output_storage import output_storage


class OutputStorageTests(unittest.TestCase):
    def test_default_uses_aws_credentials_and_bucket(self):
        with patch.dict(os.environ, {}, clear=True), patch("serverless.common.output_storage.boto3.client") as client:
            output, bucket, is_r2 = output_storage()
        client.assert_called_once_with("s3")
        self.assertIs(output, client.return_value)
        self.assertEqual("soilie3d-data", bucket)
        self.assertFalse(is_r2)

    def test_r2_uses_only_explicit_secret_credentials(self):
        settings = {"OUTPUT_STORAGE_PROVIDER": "r2", "OUTPUT_R2_BUCKET": "outputs",
                    "OUTPUT_R2_ENDPOINT": "https://" + "a" * 32 + ".r2.cloudflarestorage.com",
                    "OUTPUT_R2_SECRET_ARN": "arn:aws:secretsmanager:region:account:secret:outputs"}
        secrets, r2 = MagicMock(), MagicMock()
        secrets.get_secret_value.return_value = {"SecretString": json.dumps({"access_key_id": "r2-key", "secret_access_key": "r2-secret"})}
        with patch.dict(os.environ, settings, clear=True), patch("serverless.common.output_storage.boto3.client", side_effect=[secrets, r2]) as client:
            output, bucket, is_r2 = output_storage()
        self.assertEqual(client.call_args_list[0].args, ("secretsmanager",))
        self.assertEqual(client.call_args_list[1].kwargs["aws_access_key_id"], "r2-key")
        self.assertEqual(client.call_args_list[1].kwargs["aws_secret_access_key"], "r2-secret")
        self.assertEqual(client.call_args_list[1].kwargs["region_name"], "auto")
        self.assertEqual((output, bucket, is_r2), (r2, "outputs", True))

    def test_r2_rejects_untrusted_endpoint_and_incomplete_configuration(self):
        with patch.dict(os.environ, {"OUTPUT_STORAGE_PROVIDER": "r2", "OUTPUT_R2_ENDPOINT": "https://example.com"}, clear=True), patch("serverless.common.output_storage.boto3.client") as client:
            with self.assertRaises(ValueError):
                output_storage()
            client.assert_not_called()

    def test_partial_deletion_is_reported(self):
        env = {"JOB_TABLE": "test", "QUEUE_URL": "test", "VISITOR_HMAC_SECRET": "test",
               "GALLERY_AUTH_BUCKET": "test", "AWS_DEFAULT_REGION": "ca-central-1",
               "AWS_EC2_METADATA_DISABLED": "true"}
        with patch.dict(os.environ, env):
            from serverless.api import handler
            with patch.object(handler, "output_s3") as output:
                output.delete_objects.return_value = {"Errors": [{"Code": "AccessDenied"}]}
                with self.assertRaises(ClientError):
                    handler._delete_prefix("gallery/example")


if __name__ == "__main__":
    unittest.main()
