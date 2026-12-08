"""Extract minimal review evidence from a collector's and a judge's Codex rollouts.

Only the selected spawn and judge turn contribute evidence. A rollout may
contain encrypted orchestration text, unrelated user data or private reasoning.
The collector keeps those logs in place. The exported record contains hashes,
runtime identifiers and observed settings. The answer is saved verbatim.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
from uuid import UUID

from serverless.cloud_benchmark.review_agent_packet import launcher_message, loader_code


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def events(path, offset=0):
    with Path(path).open('rb') as stream:
        if offset:
            check(0 < offset <= Path(path).stat().st_size, 'Invalid rollout offset')
            stream.seek(offset - 1)
            check(stream.read(1) == b'\n', 'Offset must follow a complete event')
        for line in stream:
            event = json.loads(line)
            yield event['type'], event['payload'], sha(line)


def once(values, label):
    check(len(values) == 1, 'Expected one ' + label)
    return values[0]


def parent_spawn(parent, task, parent_id, offset):
    with Path(parent).open('rb') as f:
        first = json.loads(f.readline())
    check(first['type'] == 'session_meta' and first['payload']['id'] == parent_id,
          'Selected judge belongs to another parent')
    call_id = None
    spawn_hash = result_hash = None
    for kind, p, event_hash in events(parent, offset):
        if kind != 'response_item':
            continue
        if p.get('type') == 'function_call' and p.get('namespace') == 'collaboration' and p.get('name') == 'spawn_agent':
            args = json.loads(p['arguments'])
            if args['task_name'] != task:
                continue
            check(call_id is None, 'Task name dispatched more than once')
            check(args.get('model') == 'gpt-6.2-astra' and args.get('reasoning_effort') == 'max'
                  and args.get('fork_turns') == 'none', 'Incorrect spawn settings')
            call_id, spawn_hash = p['call_id'], event_hash
        elif call_id and p.get('type') == 'function_call_output' and p['call_id'] == call_id:
            check(result_hash is None and json.loads(p['output']) == {'task_name': '/root/' + task},
                  'Unexpected spawn result')
            result_hash = event_hash
    check(spawn_hash and result_hash, 'Matching parent spawn and acknowledgment are required')
    return spawn_hash, result_hash


def extract(parent, child, packet_path, packet_sha, parent_offset=0):
    path = Path(packet_path).resolve(strict=True)
    raw = path.read_bytes()
    check(sha(raw) == packet_sha, 'Neutral packet bytes changed')
    packet = json.loads(raw)
    check(set(packet) == {'message', 'messageSha256', 'imagePngBase64', 'imageSha256'}, 'Unexpected packet fields')
    png = base64.b64decode(packet['imagePngBase64'], validate=True)
    check(sha(png) == packet['imageSha256'] and sha(packet['message'].encode()) == packet['messageSha256'],
          'Neutral inputs differ from their hashes')
    # Collect only event kinds that are independently required to verify one
    # submission. In particular, never copy model reasoning into review data.
    meta, contexts, calls, outputs = [], [], [], []
    finals, completions, envelope, starts = [], [], [], []
    user_messages = 0
    for kind, p, fingerprint in events(child):
        t = p.get('type')
        if kind == 'session_meta':
            meta.append((p['id'], p['source']['subagent']['thread_spawn']))
        elif kind == 'turn_context':
            contexts.append((p, fingerprint))
        elif kind == 'event_msg' and t == 'task_started':
            starts.append(p.get('turn_id'))
        elif kind == 'event_msg' and t == 'task_complete':
            completions.append(p)
        elif kind == 'response_item':
            if (t or '').endswith('_call'):
                calls.append((p, fingerprint))
            elif t in ('custom_tool_call_output', 'function_call_output'):
                outputs.append((p, fingerprint))
            elif t == 'agent_message':
                envelope.append((p['author'], p['recipient']))
            elif t == 'message' and p.get('role') == 'user':
                user_messages += 1
                check(all(b.get('type') == 'input_text' and b['text'].startswith(('# AGENTS.md instructions',
                          '<environment_context>')) for b in p['content']), 'Unexpected judge user message')
            elif t == 'message' and p.get('role') == 'assistant' and p.get('phase') == 'final_answer':
                finals.append((p, fingerprint))
    context_id, spawning = once(meta, 'child identity')
    path_name, parent_id = spawning['agent_path'], spawning['parent_thread_id']
    check(re.fullmatch(r'/root/[a-z0-9_]+', path_name) and spawning['depth'] == 1,
          'A direct child of the collection owner is required')
    task = path_name.rsplit('/', 1)[-1]
    check(once(envelope, 'dispatch envelope') == ('/root', path_name) and user_messages <= 1,
          'Judge received additional instructions')
    runtime, context_hash = once(contexts, 'runtime turn')
    turn = runtime['turn_id']
    for identifier in (turn, parent_id, context_id):
        UUID(identifier)
    check(once(starts, 'start') == turn and runtime['model'] == 'gpt-6.2-astra' and runtime['effort'] == 'max',
          'Incorrect model, effort or turn')
    call, call_hash = once(calls, 'permitted tool call')
    check(call['type'] == 'custom_tool_call' and call['name'] == 'exec'
          and call['input'].rstrip('\n') == loader_code(path, packet_sha), 'Unexpected judge tool or changed loader')
    output, output_hash = once(outputs, 'tool result')
    check(output['call_id'] == call['call_id'] and output['type'] == 'custom_tool_call_output', 'Tool output mismatch')
    blocks = output['output']
    # The first text block describes the tool's successful execution. The
    # following two blocks are exactly what the judge receives from the packet.
    check(len(blocks) == 3 and blocks[0].get('type') == 'input_text'
          and re.fullmatch(r'Script completed\nWall time [0-9.]+ seconds\nOutput:\s*', blocks[0]['text'])
          and blocks[1] == {'type': 'input_text', 'text': packet['message']}
          and blocks[2]['type'] == 'input_image' and blocks[2]['image_url'].startswith('data:image/png;base64,'),
          'Unexpected text or image in delivered tool result')
    check(base64.b64decode(blocks[2]['image_url'].split(',', 1)[1], validate=True) == png,
          'Delivered image bytes differ')
    final, final_hash = once(finals, 'final assistant message')
    part = once(final['content'], 'final text')
    check(part['type'] == 'output_text' and isinstance(part['text'], str) and part['text'].strip(), 'Missing raw answer')
    completion = once(completions, 'completed turn')
    check(completion['turn_id'] == turn and completion['last_agent_message'] == part['text'], 'Terminal result differs')
    spawn_hash, return_hash = parent_spawn(parent, task, parent_id, parent_offset)
    raw_response = part['text'].encode('utf-8')
    launch = launcher_message(path, packet_sha).encode()
    evidence = {
        'schemaVersion': 1, 'source': 'collector-runtime-trace', 'taskId': task, 'contextId': context_id,
        'parentContextId': parent_id, 'turnId': turn, 'agentPath': path_name,
        'spawn': {'tool': 'collaboration.spawn_agent', 'model': runtime['model'], 'reasoningEffort': 'max',
                  'forkTurns': 'none', 'messageSha256': sha(launch), 'messageHashSource': 'collector-launch-input'},
        'runtime': {'model': runtime['model'], 'effort': 'max', 'turnCount': 1},
        'attachment': {'tool': 'functions.exec', 'toolCallCount': 1, 'imageSha256': sha(png),
                       'messageSha256': packet['messageSha256'], 'packetSha256': packet_sha,
                       'toolCallSha256': call_hash, 'toolResultSha256': output_hash},
        'final': {'rawSha256': sha(raw_response), 'sourceEventSha256': final_hash}, 'delegated': False,
        'provenance': {'spawnCallSha256': spawn_hash, 'spawnResultSha256': return_hash,
                       'runtimeContextSha256': context_hash},
    }
    return evidence, raw_response, launch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('parent-rollout', 'child-rollout', 'packet', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--packet-sha256', required=True)
    parser.add_argument('--parent-byte-offset', type=int, default=0)
    args = parser.parse_args()
    output = args.output.resolve()
    scratch = Path(__file__).resolve().parents[2] / '.codex'
    check(output != scratch and output.is_relative_to(scratch), 'Use a dedicated project scratch directory')
    evidence, raw, launch = extract(args.parent_rollout, args.child_rollout, args.packet,
                                    args.packet_sha256, args.parent_byte_offset)
    output.mkdir(parents=True, exist_ok=True)
    for name, data in [('runtime-evidence.json', json.dumps(evidence, sort_keys=True, separators=(',', ':')).encode()),
                       ('raw-response.txt', raw), ('launcher-message.txt', launch)]:
        file = output / name
        if file.exists():
            check(file.read_bytes() == data, 'Existing capture differs')
        else:
            with file.open('xb') as sink:
                sink.write(data)
    print(json.dumps({'taskId': evidence['taskId'], 'contextId': evidence['contextId'], 'rawSha256': sha(raw)}))


if __name__ == '__main__':
    main()
