"""Synthetic local captures only; no model/provider calls are made."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from serverless.cloud_benchmark import review_provider as provider
from serverless.cloud_benchmark.review_provider import (
    apply_review_config, compose_chatgpt_message, require_runner_provider,
    select_review_config, validate_execution_artifacts, validate_execution_receipt,
    validate_protocol_execution,
)
from serverless.cloud_benchmark.staged_pilot import (
    SCHEMA, VERSION, delivery_prompt, digest, load_frozen, record, results,
    write_new,
)
from serverless.cloud_benchmark.full_review import results as full_results
from serverless.cloud_benchmark.run_staged_pilot import command, recover_completed, run as run_pilot, run_one
from serverless.cloud_benchmark.run_full_review import run as run_full


class ReviewProviderTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).parents[2] / ".codex" / "tests" / "review-provider"
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def protocol(self, model="GPT-6 Astra"):
        p = {"model": "gpt-5.6-sol", "reasoningEffort": "xhigh",
             "reviewers": [{"reviewerId": "r", "model": "gpt-5.6-sol", "reasoningEffort": "xhigh",
                            "reportedModel": "GPT-5.6 Sol", "reportedReasoningEffort": "Extra High"}]}
        apply_review_config(p, select_review_config("chatgpt", model, "max"))
        return p

    def capture(self, backend_alias=None, model="GPT-6 Astra"):
        """A clearly synthetic saved-UI fixture, not proof of a real invocation."""
        p = self.protocol(model)
        reviewer = p["reviewers"][0]
        reviewer.update(reviewPrompt="Synthetic dimension prompt.", systemPrompt="Synthetic rubric instruction.")
        reviewer.update(promptHash=digest(reviewer["reviewPrompt"].encode()),
                        systemPromptHash=digest(reviewer["systemPrompt"].encode()))
        row = {"assignmentId": "a", "reviewerId": "r", "pairId": "p", "profile": "orientation",
               "baseline": "layoutgpt", "roomType": "bedroom", "repeatOf": None, "pairedWith": "b",
               "leftCondition": "soilie", "rightCondition": "layoutgpt", "evidence": {}}
        p.update(assignments=[row], rubricVersion=VERSION, outputSchema=deepcopy(SCHEMA),
                 retainedRoomFunctionSha256=digest([]), evidenceInstruction="Synthetic neutral facts.",
                 developmentPairIds=[], aggregation={"interpretation": "Synthetic only."})
        row["evidenceSha256"] = digest(row["evidence"])
        prompt = delivery_prompt(p, row)
        row["deliveryPromptHash"] = digest(prompt.encode())
        message = compose_chatgpt_message(p, reviewer, prompt)
        packet = {"file": "packets/a.png", "imageSha256": digest(b"Synthetic image bytes")}
        answer = {"judgement": "tie", "errorChoice": "neither", "confidence": 3, "note": "Synthetic only."}
        raw = json.dumps(answer)
        observed = {"provider": "chatgpt", "modelLabel": "GPT-6", "effortLabel": "Pro (5 of 5)",
                    "effortIsTop": True, "source": "visible-ui",
                    "backendAlias": backend_alias, "backendAliasVisibleText": backend_alias}
        if model == "GPT-6.2 Astra":
            observed.update(modelLabel="GPT-6.2 Astra", effortLabel="Max", effortIsTop=False)
        delivery = {"imageSha256": packet["imageSha256"], "promptHash": reviewer["promptHash"],
                    "systemPromptHash": reviewer["systemPromptHash"],
                    "deliveryPromptHash": row["deliveryPromptHash"], "evidenceSha256": row["evidenceSha256"],
                    "userMessageSha256": digest(message.encode())}
        instruction = {"actualMessageRole": "user", "hiddenSystemPromptControlled": False,
                       "requestedRubricTextSha256": reviewer["systemPromptHash"]}
        ui = {"observedExecution": observed, "assistantText": raw, "threadId": "synthetic-thread",
              "temporaryChat": True, "priorMessagesVisible": 0, "toolUseObserved": False,
              "attachmentState": "uploaded", "visibleModelText": observed["modelLabel"],
              "visibleEffortText": observed["effortLabel"], "delivery": delivery,
              "instructionDelivery": instruction, "userMessageText": message}
        workspace = self.root / "execution" / "a"
        workspace.mkdir(parents=True)
        for name, text in {"raw-response.txt": raw, "ui-evidence.json": json.dumps(ui),
                           "prompt.txt": prompt, "system.txt": reviewer["systemPrompt"],
                           "message.txt": message}.items():
            (workspace / name).write_bytes(text.encode())
        (workspace / "pair.png").write_bytes(b"Synthetic image bytes")
        receipt = {**delivery, "model": p["model"], "reasoningEffort": "max", "provider": "chatgpt",
                   "declaredExecution": deepcopy(p["reviewExecution"]["declared"]),
                   "observedExecution": {**observed, "evidenceSha256": digest((workspace / "ui-evidence.json").read_bytes())},
                   "rawCaptureSha256": digest(raw.encode()), "runner": "chatgpt visible-ui",
                   "toolUseObserved": False, "isolatedContext": True, "threadId": "synthetic-thread",
                   "instructionDelivery": instruction}
        write_new(self.root / "private/retained-room-function.json", [])
        write_new(self.root / "protocol.json", p)
        write_new(self.root / "protocol-sha256.json", {"sha256": digest(p)})
        write_new(self.root / "packets/index.json", {"a": packet})
        (self.root / "packets/a.png").write_bytes(b"Synthetic image bytes")
        write_new(self.root / "preflight.json", {"passed": True, "protocolSha256": digest(p),
                  "packetIndexSha256": digest({"a": packet})})
        return p, row, reviewer, packet, receipt, answer

    def capture_pair(self):
        """Two synthetic contexts sharing the same frozen protocol and index."""
        values = self.capture()
        p, row, reviewer, packet, receipt, answer = values
        second = {**deepcopy(row), "assignmentId": "b", "pairedWith": "a",
                  "leftCondition": row["rightCondition"], "rightCondition": row["leftCondition"]}
        p["assignments"].append(second)
        workspace = self.root / "execution/b"
        workspace.mkdir()
        for path in (self.root / "execution/a").iterdir():
            (workspace / path.name).write_bytes(path.read_bytes())
        ui_path = workspace / "ui-evidence.json"
        ui = json.loads(ui_path.read_bytes())
        ui["threadId"] = "synthetic-thread-b"
        ui_path.write_bytes(json.dumps(ui).encode())
        second_receipt = deepcopy(receipt)
        second_receipt["threadId"] = ui["threadId"]
        second_receipt["observedExecution"]["evidenceSha256"] = digest(ui_path.read_bytes())
        index = {"a": packet, "b": packet}
        for path, value in (("protocol.json", p), ("protocol-sha256.json", {"sha256": digest(p)}),
                            ("packets/index.json", index),
                            ("preflight.json", {"passed": True, "protocolSha256": digest(p),
                                                "packetIndexSha256": digest(index)})):
            (self.root / path).write_bytes(json.dumps(value).encode())
        record(self.root, "a", answer, receipt)
        record(self.root, "b", answer, second_receipt)
        return values

    def validate(self, values):
        p, row, reviewer, packet, receipt, answer = values
        validate_execution_artifacts(self.root, p, row, reviewer, packet, receipt, answer)

    def subagent_capture(self):
        """Clearly synthetic runtime fixture; never evidence of a real launch."""
        import base64
        from serverless.cloud_benchmark.review_agent_packet import launcher_message
        p, row, reviewer, packet, old, answer = self.capture()
        apply_review_config(p, select_review_config('codex-subagent', 'GPT-6.2 Astra', 'max'))
        workspace = self.root / 'execution/a'
        raw = (workspace / 'raw-response.txt').read_bytes()
        image = (workspace / 'pair.png').read_bytes()
        message = (workspace / 'message.txt').read_text(encoding='utf-8')
        neutral = (json.dumps({'message': message, 'imagePngBase64': base64.b64encode(image).decode('ascii'),
                              'messageSha256': digest(message.encode()), 'imageSha256': digest(image)},
                             sort_keys=True) + '\n').encode()
        packet_path = str(self.root / ('f' * 32) / 'packet.json')
        launcher = launcher_message(packet_path, digest(neutral)).encode()
        (workspace / 'launcher-message.txt').write_bytes(launcher)
        (workspace / 'ui-evidence.json').unlink()
        context_id = '01234567-89ab-cdef-0123-456789abcdef'
        task_id = 'f' * 32
        evidence = {'schemaVersion': 1, 'source': 'collector-runtime-trace', 'taskId': task_id,
                    'contextId': context_id, 'parentContextId': 'synthetic-parent', 'turnId': 'synthetic-turn',
                    'agentPath': '/root/' + task_id,
                    'spawn': {'tool': 'collaboration.spawn_agent', 'model': 'gpt-6.2-astra',
                              'reasoningEffort': 'max', 'forkTurns': 'none', 'messageSha256': digest(launcher),
                              'messageHashSource': 'collector-launch-input'},
                    'runtime': {'model': 'gpt-6.2-astra', 'effort': 'max', 'turnCount': 1},
                    'attachment': {'tool': 'functions.exec', 'toolCallCount': 1, 'imageSha256': digest(image),
                                   'messageSha256': digest(message.encode()), 'packetSha256': digest(neutral),
                                   'toolCallSha256': '1' * 64, 'toolResultSha256': '2' * 64},
                    'final': {'rawSha256': digest(raw), 'sourceEventSha256': '3' * 64}, 'delegated': False,
                    'provenance': {'spawnCallSha256': '4' * 64, 'spawnResultSha256': '5' * 64,
                                   'runtimeContextSha256': '6' * 64}}
        evidence_raw = json.dumps(evidence).encode()
        (workspace / 'runtime-evidence.json').write_bytes(evidence_raw)
        receipt = {**old, 'model': p['model'], 'provider': 'codex-subagent', 'runner': 'codex isolated-subagent',
                   'declaredExecution': deepcopy(p['reviewExecution']['declared']),
                   'observedExecution': {'provider': 'codex-subagent', 'model': 'gpt-6.2-astra',
                        'reasoningEffort': 'max', 'forkTurns': 'none', 'delegated': False,
                        'source': 'collector-runtime-trace', 'backendAlias': None, 'evidenceSha256': digest(evidence_raw)},
                   'taskId': task_id, 'threadId': context_id, 'packetPath': packet_path,
                   'packetSha256': digest(neutral), 'launcherMessageSha256': digest(launcher),
                   'protocolSha256': digest(p), 'manifestSha256': '7' * 64,
                   'toolUseObserved': True, 'toolPolicy': 'neutral-packet-acquisition-only', 'delegationObserved': False,
                   'instructionDelivery': {**provider.SUBAGENT_DELIVERY, 'requestedRubricTextSha256': reviewer['systemPromptHash']}}
        for name, value in (('protocol.json', p), ('protocol-sha256.json', {'sha256': digest(p)}),
                            ('preflight.json', {'passed': True, 'protocolSha256': digest(p),
                                                'packetIndexSha256': digest({'a': packet})})):
            (self.root / name).write_bytes(json.dumps(value).encode())
        return p, row, reviewer, packet, receipt, answer

    def test_isolated_subagent_runtime_fixture_validates_and_counts_without_work_ui(self):
        values = self.subagent_capture()
        self.assertEqual(4, values[0]['reviewExecution']['schemaVersion'])
        self.validate(values)
        record(self.root, 'a', values[5], values[4])
        self.assertEqual(1, full_results(self.root)['responses'])

    def test_subagent_rejects_changed_model_effort_inheritance_delegation_or_attachment(self):
        values = self.subagent_capture()
        path = self.root / 'execution/a/runtime-evidence.json'
        original = json.loads(path.read_bytes())
        for section, field, replacement in (
            ('spawn', 'forkTurns', 'all'), ('spawn', 'model', 'gpt-6-luna'),
            ('runtime', 'effort', 'high'), ('runtime', 'turnCount', 2),
            ('attachment', 'toolCallCount', 2), ('attachment', 'imageSha256', '0' * 64),
            ('final', 'rawSha256', '0' * 64),
        ):
            changed = deepcopy(original)
            changed[section][field] = replacement
            path.write_bytes(json.dumps(changed).encode())
            values[4]['observedExecution']['evidenceSha256'] = digest(path.read_bytes())
            with self.subTest(section=section, field=field), self.assertRaises(ValueError):
                self.validate(values)
        changed = deepcopy(original)
        changed['delegated'] = True
        path.write_bytes(json.dumps(changed).encode())
        values[4]['observedExecution']['evidenceSha256'] = digest(path.read_bytes())
        with self.assertRaises(ValueError):
            self.validate(values)

    def test_subagent_does_not_accept_work_receipt_or_invented_backend_alias(self):
        values = self.subagent_capture()
        for field, replacement in (('provider', 'chatgpt'), ('source', 'visible-ui'), ('backendAlias', 'pretend-snapshot')):
            changed = deepcopy(values)
            changed[4]['observedExecution'][field] = replacement
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.validate(changed)

    def test_legacy_protocol_representation_is_unchanged(self):
        p = {"model": "gpt-5.6-sol", "reasoningEffort": "xhigh", "reviewers": []}
        old = deepcopy(p)
        self.assertIsNone(select_review_config())
        apply_review_config(p, None)
        self.assertEqual(p, old)
        require_runner_provider(p, "codex")

    def test_request_never_claims_backend_alias_or_observed_invocation(self):
        p = self.protocol()
        self.assertEqual(p["model"], "GPT-6 Astra")
        self.assertEqual(p["modelIdentityKind"], "requested-family")
        self.assertNotIn("backendAlias", p["reviewExecution"]["declared"])
        self.assertIsNone(p["reviewExecution"]["observed"])
        self.assertIsNone(p["reviewers"][0]["observedExecution"])
        self.assertIsNone(p["reviewers"][0]["reportedModel"])
        self.assertEqual(select_review_config("chatgpt", "gpt-6-astra", "max"),
                         select_review_config("chatgpt", "GPT-6 Astra", "max"))
        validate_protocol_execution(p)

    def test_astra_62_request_is_versioned_without_relabelling_old_protocols(self):
        config = select_review_config("chatgpt", "GPT-6.2 Astra", "max")
        self.assertEqual(3, config["schemaVersion"])
        self.assertEqual("GPT-6.2 Astra", config["declared"]["modelFamily"])
        self.assertEqual(config, select_review_config("chatgpt", "gpt-6.2-astra", "max"))
        self.assertEqual(2, self.protocol()["reviewExecution"]["schemaVersion"])
        p = self.protocol("GPT-6.2 Astra")
        validate_protocol_execution(p)
        p["reviewExecution"]["schemaVersion"] = 2
        with self.assertRaises(ValueError):
            validate_protocol_execution(p)

    def test_astra_62_max_saved_capture_counts_and_frozen_protocol_loads(self):
        values = self.capture(model="GPT-6.2 Astra")
        self.assertEqual(values[0], load_frozen(self.root))
        self.assertIs(False, values[4]["observedExecution"]["effortIsTop"])
        self.validate(values)
        record(self.root, "a", values[5], values[4])
        self.assertEqual(1, full_results(self.root)["responses"])

    def test_astra_62_r2_seal_accepts_the_frozen_configuration_without_a_judge(self):
        from serverless.cloud_benchmark.review_r2 import main
        p = self.protocol("GPT-6.2 Astra")
        p.update(stage="full_counterbalanced", fullCampaignAuthorized=True,
                 retainedRoomFunctionSha256=digest([]))
        write_new(self.root / "private/retained-room-function.json", [])
        write_new(self.root / "protocol.json", p)
        write_new(self.root / "protocol-sha256.json", {"sha256": digest(p)})
        write_new(self.root / "diagram-audit.json", {"passed": True, "protocolSha256": digest(p)})
        with patch("sys.argv", ["review_r2", "--credentials", "unused", "seal", "--root",
                                str(self.root), "--owner", "test-owner"]), \
                patch("serverless.cloud_benchmark.review_r2.vault_for") as vault, \
                patch("serverless.cloud_benchmark.run_staged_pilot.preflight") as preflight, \
                patch.dict("os.environ"), patch("builtins.print"):
            vault.return_value.seal.return_value = 4
            main()
            preflight.assert_called_once_with(self.root)
            vault.return_value.seal.assert_called_once_with(self.root)

    def test_astra_62_requires_visible_version_and_max_without_delegation(self):
        values = self.capture(model="GPT-6.2 Astra")
        p, _, _, _, receipt, _ = values
        original = deepcopy(receipt["observedExecution"])
        for label in provider.ASTRA_62_LABELS:
            receipt["observedExecution"] = {**original, "modelLabel": label}
            validate_execution_receipt(receipt, p)
        for change in ({"modelLabel": "GPT-6"}, {"modelLabel": "GPT-6 Astra"},
                       {"effortLabel": "Ultra"}, {"effortLabel": "High"},
                       {"effortLabel": "max"}, {"delegated": True},
                       {"effortIsTop": None}):
            receipt["observedExecution"] = {**original, **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_execution_receipt(receipt, p)
        receipt["observedExecution"] = original
        receipt["toolUseObserved"] = True
        with self.assertRaises(ValueError):
            validate_execution_receipt(receipt, p)

    def test_astra_62_metadata_cannot_replace_the_retained_visible_labels(self):
        values = self.capture(model="GPT-6.2 Astra")
        values[4]["observedExecution"]["modelLabel"] = "Astra 6.2"
        # Even an allowed label must match the actual saved UI observation.
        with self.assertRaises(ValueError):
            self.validate(values)

    def test_partial_requests_and_unrelated_family_or_lower_effort_fail(self):
        for args in [("chatgpt", None, "max"), ("codex", "GPT-6 Astra", "max"),
                     ("chatgpt", "GPT-6 Astra", "xhigh"), ("chatgpt", "gpt-5.6-sol", "max")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                select_review_config(*args)

    def test_config_is_copied_and_cannot_claim_frozen_observation(self):
        config = select_review_config("chatgpt", "GPT-6 Astra", "max")
        p = self.protocol()
        config["declared"]["modelFamily"] = "Sol"
        self.assertEqual(p["model"], "GPT-6 Astra")
        p["reviewExecution"]["observed"] = {"modelLabel": "GPT-6"}
        with self.assertRaises(ValueError):
            validate_protocol_execution(p)

    def test_codex_refuses_before_workspace_or_subprocess(self):
        p = self.protocol()
        with patch("serverless.cloud_benchmark.run_staged_pilot.subprocess.run") as run:
            with self.assertRaises(ValueError):
                run_one(self.root, p, {"reviewerId": "r", "assignmentId": "a"}, "codex", threading.Event())
            run.assert_not_called()
        self.assertFalse((self.root / "execution").exists())
        with self.assertRaises(ValueError):
            command("codex", Path("unused"), p["reviewers"][0])

    def test_codex_collectors_refuse_before_preflight_or_session_files(self):
        protocol = self.protocol()
        cases = [
            ("run_staged_pilot", lambda: run_pilot(self.root, "codex")),
            ("run_full_review", lambda: run_full(self.root, "codex")),
            ("run_staged_pilot", lambda: recover_completed(self.root)),
        ]
        for name, invoke in cases:
            module = "serverless.cloud_benchmark." + name
            with self.subTest(entry_point=invoke), patch(module + ".load_frozen", return_value=protocol), \
                    patch(module + ".preflight") as preflight, patch(module + ".results") as results, \
                    patch(module + ".subprocess.check_output") as subprocess_call:
                with self.assertRaisesRegex(ValueError, "ChatGPT campaign cannot execute through Codex"):
                    invoke()
                preflight.assert_not_called()
                results.assert_not_called()
                subprocess_call.assert_not_called()
                self.assertEqual([], list(self.root.iterdir()))

    def test_positive_unknown_backend_with_actual_saved_captures_counts(self):
        values = self.capture()
        p, row, reviewer, packet, receipt, answer = values
        self.assertIsNone(receipt["observedExecution"]["backendAlias"])
        validate_execution_receipt(receipt, p)
        self.validate(values)
        record(self.root, "a", answer, receipt)
        self.assertEqual(1, results(self.root)["responses"])
        self.assertEqual(1, full_results(self.root)["responses"])
        with self.assertRaises(FileExistsError):
            record(self.root, "a", answer, receipt)

    def test_shared_frozen_inputs_are_audited_once_per_result_pass(self):
        self.capture_pair()
        read_bytes, read_text = Path.read_bytes, Path.read_text
        for counter in (results, full_results):
            reads = Counter()
            def tracked_bytes(path):
                reads[path.relative_to(self.root).as_posix()] += 1
                return read_bytes(path)
            def tracked_text(path, *args, **kwargs):
                reads[path.relative_to(self.root).as_posix()] += 1
                return read_text(path, *args, **kwargs)
            with self.subTest(counter=counter.__module__), \
                    patch.object(Path, "read_bytes", tracked_bytes), \
                    patch.object(Path, "read_text", tracked_text), \
                    patch.object(provider, "_value_sha", wraps=provider._value_sha) as hashed:
                self.assertEqual(2, counter(self.root)["responses"])
            protocol_hashes = [call for call in hashed.call_args_list
                               if isinstance(call.args[0], dict) and "reviewExecution" in call.args[0]]
            self.assertEqual(1, len(protocol_hashes))
            self.assertEqual(1, reads["packets/index.json"])
            self.assertEqual(1, reads["preflight.json"])
            for assignment in ("a", "b"):
                for name in ("raw-response.txt", "ui-evidence.json", "pair.png",
                             "prompt.txt", "system.txt", "message.txt"):
                    self.assertEqual(1, reads[f"execution/{assignment}/{name}"])

    def test_later_result_pass_rechecks_changed_shared_inputs(self):
        self.capture_pair()
        for counter in (results, full_results):
            self.assertEqual(2, counter(self.root)["responses"])
            for filename in ("packets/index.json", "preflight.json"):
                path = self.root / filename
                original = path.read_bytes()
                value = json.loads(original)
                if filename == "preflight.json":
                    value["passed"] = False
                else:
                    value["a"]["imageSha256"] = "0" * 64
                path.write_bytes(json.dumps(value).encode())
                try:
                    with self.subTest(counter=counter.__module__, filename=filename), self.assertRaises(ValueError):
                        counter(self.root)
                finally:
                    path.write_bytes(original)
                self.assertEqual(2, counter(self.root)["responses"])

    def test_empty_campaign_does_not_require_execution_preflight(self):
        self.capture()
        (self.root / "preflight.json").unlink()
        for counter in (results, full_results):
            with self.subTest(counter=counter.__module__):
                self.assertEqual(0, counter(self.root)["responses"])

    def test_shared_input_audit_does_not_skip_another_context_capture(self):
        self.capture_pair()
        path = self.root / "execution/b/raw-response.txt"
        path.write_bytes(path.read_bytes() + b" ")
        for counter in (results, full_results):
            with self.subTest(counter=counter.__module__), self.assertRaises(ValueError):
                counter(self.root)

    def test_actual_visible_backend_alias_is_separate_from_requested_family(self):
        values = self.capture("gpt-6.2-astra")
        self.validate(values)
        self.assertEqual(values[0]["model"], "GPT-6 Astra")
        self.assertEqual(values[4]["observedExecution"]["backendAlias"], "gpt-6.2-astra")
        values[4]["observedExecution"]["backendAliasVisibleText"] = None
        with self.assertRaises(ValueError):
            validate_execution_receipt(values[4], values[0])

    def test_hash_syntax_metadata_without_saved_capture_cannot_count(self):
        values = self.capture()
        p, row, reviewer, packet, receipt, answer = values
        (self.root / "execution/a/raw-response.txt").unlink()
        validate_execution_receipt(receipt, p)
        with self.assertRaises(ValueError):
            record(self.root, "a", answer, receipt)
        self.assertFalse((self.root / "responses/a.json").exists())
        # Even a response file supplied outside record cannot bypass count audit.
        write_new(self.root / "responses/a.json", {**row, **answer, "rubricVersion": VERSION,
                  "promptHash": reviewer["promptHash"], "receipt": receipt})
        for counter in (results, full_results):
            with self.assertRaises(ValueError):
                counter(self.root)

    def test_saved_raw_answer_must_parse_and_equal_counted_answer(self):
        values = self.capture()
        values[5]["judgement"] = "left"
        with self.assertRaises(ValueError):
            self.validate(values)
        path = self.root / "execution/a/raw-response.txt"
        path.write_bytes(b"not JSON")
        values[4]["rawCaptureSha256"] = digest(path.read_bytes())
        with self.assertRaises(ValueError):
            self.validate(values)

    def test_raw_or_ui_byte_mutation_is_detected_on_recount(self):
        values = self.capture()
        record(self.root, "a", values[5], values[4])
        path = self.root / "execution/a/ui-evidence.json"
        path.write_bytes(path.read_bytes() + b" ")
        for counter in (results, full_results):
            with self.assertRaises(ValueError):
                counter(self.root)

    def test_frozen_packet_prompt_and_case_hashes_are_rechecked(self):
        values = self.capture()
        for filename in ("pair.png", "prompt.txt", "system.txt", "message.txt"):
            path = self.root / "execution/a" / filename
            original = path.read_bytes()
            path.write_bytes(original + b"changed")
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.validate(values)
            path.write_bytes(original)
        values[1]["evidenceSha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.validate(values)

    def test_parsed_raw_json_types_cannot_be_relabelled(self):
        values = self.capture()
        workspace = self.root / "execution/a"
        raw = (workspace / "raw-response.txt").read_text().replace('"confidence": 3', '"confidence": 3.0')
        (workspace / "raw-response.txt").write_bytes(raw.encode())
        ui = json.loads((workspace / "ui-evidence.json").read_bytes())
        ui["assistantText"] = raw
        (workspace / "ui-evidence.json").write_bytes(json.dumps(ui).encode())
        values[4]["rawCaptureSha256"] = digest(raw.encode())
        values[4]["observedExecution"]["evidenceSha256"] = digest((workspace / "ui-evidence.json").read_bytes())
        with self.assertRaises(ValueError):
            self.validate(values)

    def test_instruction_is_visibly_user_role_without_system_control_claim(self):
        values = self.capture()
        p, row, reviewer, packet, receipt, answer = values
        self.assertEqual("user", receipt["instructionDelivery"]["actualMessageRole"])
        self.assertIs(False, receipt["instructionDelivery"]["hiddenSystemPromptControlled"])
        message = (self.root / "execution/a/message.txt").read_text()
        self.assertIn(reviewer["systemPrompt"], message)
        self.assertIn(delivery_prompt(p, row), message)
        self.validate(values)
        receipt["instructionDelivery"]["actualMessageRole"] = "system"
        with self.assertRaises(ValueError):
            self.validate(values)

    def test_new_configuration_is_frozen_and_reviewer_mismatch_fails(self):
        p = self.protocol()
        p["retainedRoomFunctionSha256"] = digest([])
        write_new(self.root / "private/retained-room-function.json", [])
        write_new(self.root / "protocol.json", p)
        write_new(self.root / "protocol-sha256.json", {"sha256": digest(p)})
        self.assertEqual(load_frozen(self.root), p)
        with self.assertRaises(FileExistsError):
            write_new(self.root / "protocol.json", p)
        p["reviewers"][0]["reasoningEffort"] = "xhigh"
        with self.assertRaises(ValueError):
            validate_protocol_execution(p)


if __name__ == "__main__":
    unittest.main()
