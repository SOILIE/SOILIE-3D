"""Transport preflighted LayoutGPT Luna/Work inputs and unscored captures on R2.

This is a manual Work handoff, not a model client, inference runner, matcher or
review validator. Existing method and pilot checks must produce eligibility.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from serverless.cloud_benchmark.research_storage import ENDPOINT, r2_client
from serverless.cloud_benchmark.review_r2 import Vault, sha


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def input_packet(plan_raw, eligibility_raw, task_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task_id):
        raise ValueError('Invalid task identity')
    plan_sha = sha(plan_raw)
    plan, gate = json.loads(plan_raw), json.loads(eligibility_raw)
    if (gate.get('schemaVersion') != 1 or gate.get('study') != 'layoutgpt-luna-work-120x120'
            or gate.get('passed') is not True or gate.get('planSha256') != plan_sha
            or gate.get('provider') != 'chatgpt-work' or gate.get('model') != 'GPT-6 Luna'
            or gate.get('effort') != 'lowest' or gate.get('targets') != {'bedroom': 120, 'living_room': 120}
            or gate.get('methodChecksPassed') is not True or task_id not in gate.get('eligibleTaskIds', [])):
        raise ValueError('Missing matching approved Luna/Work eligibility and method evidence')
    if gate.get('phase') not in ('pilot', 'full'):
        raise ValueError('Luna work requires a pilot or full-phase eligibility gate')
    if gate['phase'] == 'full' and gate.get('pilotPassed') is not True:
        raise ValueError('The fixed Luna pilot must pass before full collection')
    rows = [row for row in plan.get('requests', []) if row.get('id') == task_id]
    if len(rows) != 1:
        raise ValueError('Task must occur exactly once in the frozen source plan')
    row = rows[0]
    payload = row.get('request')
    if not isinstance(payload, dict) or not isinstance(payload.get('messages'), list) or not payload['messages']:
        raise ValueError('Original request messages are missing')
    # Two existing frozen plan versions use distinct JSON separators.
    possible = {sha(canonical(payload)), sha(json.dumps(payload, sort_keys=True).encode())}
    if row.get('requestSha256') not in possible:
        raise ValueError('Frozen original request checksum differs')
    messages = payload['messages']
    if any(set(message) != {'role', 'content'} or message['role'] not in ('system', 'user', 'assistant')
           or not isinstance(message['content'], str) for message in messages):
        raise ValueError('Unexpected prompt message structure')
    if messages[-1]['role'] != 'user':
        raise ValueError('The held-out target must end with the user prompt, not an original answer')
    return {'schemaVersion': 1, 'study': gate['study'], 'phase': gate['phase'], 'taskId': task_id,
            'sourcePlanSha256': plan_sha, 'eligibilitySha256': sha(eligibility_raw),
            'sourceRequestSha256': row['requestSha256'], 'messages': messages,
            'messagesSha256': sha(canonical(messages)), 'requestedModel': 'GPT-6 Luna',
            'requestedEffort': 'lowest', 'transport': 'chatgpt-work',
            'notes': 'Prompt transport only; no score, match, model observation or method approval is asserted.'}


def stage(client, owner, plan_raw, gate_raw, task_id):
    packet = input_packet(plan_raw, gate_raw, task_id)
    vault = Vault(client, packet['sourcePlanSha256'], owner)
    # Keep Luna state separate from the original 480-pair review namespace.
    vault.prefix = 'work-luna/' + packet['sourcePlanSha256'] + '/'
    vault.claim()
    vault.put(vault.prefix + 'plan.json', plan_raw)
    vault.put(vault.prefix + 'eligibility.json', gate_raw)
    vault.put(vault.prefix + 'inputs/' + task_id + '.json', canonical(packet))
    return packet


def read_packet(client, owner, plan_sha, task_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task_id):
        raise ValueError('Invalid task identity')
    vault = Vault(client, plan_sha, owner)
    vault.prefix = 'work-luna/' + plan_sha + '/'
    vault.check_owner()
    packet = json.loads(vault.get(vault.prefix + 'inputs/' + task_id + '.json'))
    plan_raw = vault.get(vault.prefix + 'plan.json')
    eligibility_raw = vault.get(vault.prefix + 'eligibility.json')
    if sha(plan_raw) != plan_sha or packet != input_packet(plan_raw, eligibility_raw, task_id):
        raise ValueError('Saved Work packet changed')
    return vault, packet


def capture(client, owner, plan_sha, task_id, raw, ui_raw):
    # Never claim even an unvalidated capture when either evidence stream is absent.
    if not raw or not ui_raw:
        raise ValueError('A nonempty raw response and UI evidence are both required')
    vault, packet = read_packet(client, owner, plan_sha, task_id)
    # Capture the original evidence immediately, even if it later fails method
    # validation. These immutable files are never counted as valid layouts.
    raw_key = vault.prefix + 'captures/' + task_id + '/' + sha(raw) + '.txt'
    ui_key = vault.prefix + 'captures/' + task_id + '/' + sha(ui_raw) + '.json'
    vault.put(raw_key, raw)
    vault.put(ui_key, ui_raw)
    record = {'taskId': task_id, 'sourcePlanSha256': plan_sha, 'inputSha256': sha(canonical(packet)),
              'rawKey': raw_key, 'rawSha256': sha(raw), 'uiKey': ui_key, 'uiSha256': sha(ui_raw),
              'status': 'captured_unvalidated', 'scored': False}
    identity = sha(canonical(record))
    vault.put(vault.prefix + 'captures/' + task_id + '/' + identity + '.manifest.json', canonical(record))
    return {**record, 'captureSha256': identity}


def recover(client, owner, plan_sha, task_id, capture_sha, output):
    if not re.fullmatch(r'[a-f0-9]{64}', capture_sha):
        raise ValueError('A capture SHA-256 is required')
    vault, packet = read_packet(client, owner, plan_sha, task_id)
    raw = vault.get(vault.prefix + 'captures/' + task_id + '/' + capture_sha + '.manifest.json')
    if sha(raw) != capture_sha:
        raise ValueError('Capture manifest checksum differs')
    manifest = json.loads(raw)
    if (manifest.get('taskId') != task_id or manifest.get('sourcePlanSha256') != plan_sha
            or manifest.get('inputSha256') != sha(canonical(packet)) or manifest.get('status') != 'captured_unvalidated'):
        raise ValueError('Capture identity differs from frozen Work packet')
    root = (Path(__file__).resolve().parents[2] / '.codex').resolve()
    output = Path(output).resolve()
    if not output.is_relative_to(root) or output == root or (output.exists() and any(output.iterdir())):
        raise ValueError('Use an empty output directory inside project .codex')
    files = []
    for field in ('raw', 'ui'):
        key, digest = manifest[field + 'Key'], manifest[field + 'Sha256']
        if key != vault.prefix + 'captures/' + task_id + '/' + digest + ('.txt' if field == 'raw' else '.json'):
            raise ValueError('Capture key is outside its task')
        data = vault.get(key)
        if sha(data) != digest:
            raise ValueError('Capture data checksum differs')
        files.append((field, data))
    output.mkdir(parents=True, exist_ok=True)
    for field, data in files:
        with (output / ('raw-response.txt' if field == 'raw' else 'ui-evidence.json')).open('xb') as target:
            target.write(data)


def raw_response(path, clipboard=False):
    if clipboard:
        # Clipboard text is captured as UTF-8, without line or whitespace edits.
        import tkinter
        window = tkinter.Tk()
        window.withdraw()
        try:
            return window.clipboard_get().encode('utf-8')
        finally:
            window.destroy()
    if path == '-':
        return sys.stdin.buffer.read()
    return Path(path).read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credentials', required=True)
    parser.add_argument('--owner', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('stage')
    p.add_argument('--plan', type=Path, required=True)
    p.add_argument('--eligibility', type=Path, required=True)
    p.add_argument('--task', required=True)
    p = sub.add_parser('open')
    p.add_argument('--plan-sha256', required=True)
    p.add_argument('--task', required=True)
    p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('capture')
    p.add_argument('--plan-sha256', required=True)
    p.add_argument('--task', required=True)
    raw = p.add_mutually_exclusive_group(required=True)
    raw.add_argument('--raw', help='Raw bytes file, or - to read stdin without decoding')
    raw.add_argument('--raw-clipboard', action='store_true', help='Capture current clipboard text as UTF-8')
    p.add_argument('--ui-evidence', type=Path, required=True)
    p = sub.add_parser('recover')
    p.add_argument('--plan-sha256', required=True)
    p.add_argument('--task', required=True)
    p.add_argument('--capture-sha256', required=True)
    p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    os.environ.update(SOILIE_R2_ENDPOINT=ENDPOINT, SOILIE_R2_CREDENTIAL_FILE=args.credentials)
    client = r2_client().client
    if args.command == 'stage':
        packet = stage(client, args.owner, args.plan.read_bytes(), args.eligibility.read_bytes(), args.task)
        print(json.dumps({'staged': True, 'sourcePlanSha256': packet['sourcePlanSha256'], 'task': args.task}))
    elif args.command == 'open':
        _, packet = read_packet(client, args.owner, args.plan_sha256, args.task)
        root = (Path(__file__).resolve().parents[2] / '.codex').resolve()
        output = args.output.resolve()
        if not output.is_relative_to(root) or output == root:
            raise ValueError('Packet output must remain inside project .codex')
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('xb') as target:
            target.write(json.dumps(packet, ensure_ascii=False, indent=2).encode('utf-8'))
        print(json.dumps({'opened': True, 'messagesSha256': packet['messagesSha256']}))
    elif args.command == 'capture':
        result = capture(client, args.owner, args.plan_sha256, args.task, raw_response(args.raw, args.raw_clipboard), args.ui_evidence.read_bytes())
        print(json.dumps({'captured': True, 'status': result['status'], 'rawSha256': result['rawSha256'], 'captureSha256': result['captureSha256']}))
    else:
        recover(client, args.owner, args.plan_sha256, args.task, args.capture_sha256, args.output)
        print(json.dumps({'recovered': True, 'validated': False}))


if __name__ == '__main__':
    main()
