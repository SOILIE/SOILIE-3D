import base64
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from serverless.cloud_benchmark.review_agent_packet import loader_code
from serverless.cloud_benchmark.review_agent_trace import extract, sha


def event(kind, **payload):
    return {'type': kind, 'payload': payload}


def save(path, rows):
    path.write_bytes(b''.join(json.dumps(row).encode() + b'\n' for row in rows))


class TraceEvidenceTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).resolve().parents[2] / '.codex'
        scratch.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.tmp.cleanup)
        folder = Path(self.tmp.name)
        self.parent, self.child, self.packet = (folder / f for f in ('parent.jsonl', 'child.jsonl', 'packet.json'))
        parent, child, turn = map(str, (uuid4(), uuid4(), uuid4()))
        task = 'r_29cab'
        path = '/root/' + task
        image = base64.b64encode(b'fixture image bytes').decode()
        message = 'Read only this packet.'
        self.packet.write_text(json.dumps({'imagePngBase64': image, 'imageSha256': sha(b'fixture image bytes'),
                                           'message': message, 'messageSha256': sha(message.encode())}))
        self.packet_sha = sha(self.packet.read_bytes())
        self.parent_events = [
            event('session_meta', id=parent),
            event('response_item', type='function_call', namespace='collaboration', name='spawn_agent',
                  arguments=json.dumps({'model': 'gpt-6.2-astra', 'reasoning_effort': 'max', 'fork_turns': 'none',
                                        'task_name': task, 'message': 'opaque'}), call_id='p'),
            event('response_item', type='function_call_output', call_id='p', output=json.dumps({'task_name': path}))]
        self.child_events = [
            event('session_meta', id=child, source={'subagent': {'thread_spawn': {
                'parent_thread_id': parent, 'agent_path': path, 'depth': 1}}}),
            event('event_msg', type='task_started', turn_id=turn),
            event('turn_context', model='gpt-6.2-astra', effort='max', turn_id=turn),
            event('response_item', type='agent_message', author='/root', recipient=path),
            event('response_item', type='custom_tool_call', name='exec', call_id='c',
                  input=loader_code(self.packet, self.packet_sha) + '\n'),
            event('response_item', type='custom_tool_call_output', call_id='c', output=[
                {'type': 'input_text', 'text': 'Script completed\nWall time 0.1 seconds\nOutput:\n'},
                {'type': 'input_text', 'text': message},
                {'type': 'input_image', 'image_url': 'data:image/png;base64,' + image}]),
            event('response_item', type='message', role='assistant', phase='final_answer',
                  content=[{'type': 'output_text', 'text': '{"answer": true}'}]),
            event('event_msg', type='task_complete', turn_id=turn, last_agent_message='{"answer": true}')]

    def qualify(self):
        save(self.parent, self.parent_events)
        save(self.child, self.child_events)
        return extract(self.parent, self.child, self.packet, self.packet_sha)

    def test_captures_exact_visible_response_and_runtime(self):
        evidence, raw, bootstrap = self.qualify()
        self.assertEqual(raw, b'{"answer": true}')
        self.assertEqual(evidence['spawn']['messageSha256'], sha(bootstrap))
        self.assertEqual(evidence['runtime'], {'model': 'gpt-6.2-astra', 'effort': 'max', 'turnCount': 1})

    def test_rejects_changed_attachment(self):
        self.child_events[5]['payload']['output'][2]['image_url'] = 'data:image/png;base64,WA=='
        with self.assertRaisesRegex(ValueError, 'image bytes'):
            self.qualify()

    def test_rejects_unrelated_tool_and_followup(self):
        extra = event('response_item', type='function_call', name='spawn_agent')
        self.child_events.insert(-1, extra)
        with self.assertRaisesRegex(ValueError, 'permitted tool'):
            self.qualify()
        self.child_events[-2] = event('response_item', type='agent_message', author='/root', recipient='/root/r_29cab')
        with self.assertRaisesRegex(ValueError, 'dispatch envelope'):
            self.qualify()

    def test_rejects_other_effort_or_parent(self):
        self.child_events[2]['payload']['effort'] = 'high'
        with self.assertRaisesRegex(ValueError, 'model, effort'):
            self.qualify()
        self.child_events[2]['payload']['effort'] = 'max'
        self.parent_events[0]['payload']['id'] = str(uuid4())
        with self.assertRaisesRegex(ValueError, 'another parent'):
            self.qualify()
