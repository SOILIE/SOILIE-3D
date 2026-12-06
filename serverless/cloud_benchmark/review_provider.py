"""New ChatGPT review requests and independently retained delivery evidence.

A requested model family is not a resolved backend alias. This module never
launches a model; counted answers require saved raw response and visible-UI
capture bytes, not merely declarations or syntactically valid hash strings.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

REQUESTED = {"provider": "chatgpt", "modelFamily": "GPT-6 Astra", "reasoningEffort": "max"}
ASTRA_62_REQUESTED = {"provider": "chatgpt", "modelFamily": "GPT-6.2 Astra", "reasoningEffort": "max"}
ASTRA_62_LABELS = ("GPT-6.2 Astra", "GPT-6.2-Astra", "Astra 6.2")
MODEL_LABELS = ("GPT-6", "GPT-6 Astra", "GPT-6 (Astra)")
INSTRUCTION_DELIVERY = {"actualMessageRole": "user", "hiddenSystemPromptControlled": False}


def select_review_config(provider=None, model=None, effort=None):
    if provider is model is effort is None:
        return None
    # Historical CLI spelling is accepted as a family request only. It is not
    # evidence that ChatGPT resolved to the similarly named API/backend model.
    families = {"GPT-6 Astra": (2, REQUESTED), "gpt-6-astra": (2, REQUESTED),
                "GPT-6.2 Astra": (3, ASTRA_62_REQUESTED), "gpt-6.2-astra": (3, ASTRA_62_REQUESTED)}
    if provider != "chatgpt" or model not in families or effort != "max":
        raise ValueError("Request chatgpt / GPT-6 Astra or GPT-6.2 Astra / max explicitly; backend alias is unobserved")
    version, declared = families[model]
    return {"schemaVersion": version, "declared": deepcopy(declared), "observed": None,
            "instructionDelivery": deepcopy(INSTRUCTION_DELIVERY)}


def validate_review_config(config):
    if (not isinstance(config, dict) or set(config) != {"schemaVersion", "declared", "observed", "instructionDelivery"}
            or type(config["schemaVersion"]) is not int or config["schemaVersion"] not in (2, 3)
            or config["declared"] != (REQUESTED if config["schemaVersion"] == 2 else ASTRA_62_REQUESTED) or config["observed"] is not None
            or config["instructionDelivery"] != INSTRUCTION_DELIVERY):
        raise ValueError("Invalid frozen review request")
    return config["declared"]


def apply_review_config(protocol, config):
    if config is None:
        return
    declared = validate_review_config(config)
    protocol["reviewExecution"] = deepcopy(config)
    protocol.update(model=declared["modelFamily"], modelIdentityKind="requested-family",
                    reasoningEffort=declared["reasoningEffort"])
    for reviewer in protocol["reviewers"]:
        reviewer.update(model=declared["modelFamily"], modelIdentityKind="requested-family",
                        reasoningEffort=declared["reasoningEffort"], provider=declared["provider"],
                        declaredExecution=deepcopy(declared), observedExecution=None,
                        reportedModel=None, reportedReasoningEffort=None)


def validate_protocol_execution(protocol):
    if "reviewExecution" not in protocol:
        return
    declared = validate_review_config(protocol["reviewExecution"])
    if (protocol.get("model") != declared["modelFamily"]
            or protocol.get("reasoningEffort") != declared["reasoningEffort"]
            or protocol.get("modelIdentityKind") != "requested-family"):
        raise ValueError("Frozen model family differs from declared request")
    for reviewer in protocol["reviewers"]:
        if (reviewer.get("declaredExecution") != declared or reviewer.get("observedExecution") is not None
                or reviewer.get("reportedModel") is not None or reviewer.get("reportedReasoningEffort") is not None
                or reviewer.get("modelIdentityKind") != "requested-family"
                or reviewer.get("model") != declared["modelFamily"]
                or any(reviewer.get(k) != declared[k] for k in ("provider", "reasoningEffort"))):
            raise ValueError("Reviewer differs from frozen review request")


def require_runner_provider(protocol, provider):
    validate_protocol_execution(protocol)
    declared = protocol.get("reviewExecution", {}).get("declared")
    if declared is not None and declared["provider"] != provider:
        raise ValueError("ChatGPT campaign cannot execute through Codex; verified ChatGPT image/context collector required")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _value_sha(value):
    return _sha(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def validate_execution_receipt(receipt, protocol):
    """Validate metadata structure only; call artifact validation before counting."""
    if "reviewExecution" not in protocol:
        return
    validate_protocol_execution(protocol)
    observed = receipt.get("observedExecution")
    astra_62 = protocol["reviewExecution"]["schemaVersion"] == 3
    # Max is the highest individual effort. Ultra delegates and is a separate
    # execution mode, so the UI may correctly report that Max is not top overall.
    labels = ASTRA_62_LABELS if astra_62 else MODEL_LABELS
    if (receipt.get("declaredExecution") != protocol["reviewExecution"]["declared"]
            or not isinstance(observed, dict)
            or receipt.get("provider") != "chatgpt" or observed.get("provider") != "chatgpt"
            or receipt.get("runner") != "chatgpt visible-ui"
            or receipt.get("toolUseObserved") is not False
            or receipt.get("isolatedContext") is not True
            or receipt.get("instructionDelivery") != {**INSTRUCTION_DELIVERY,
                   "requestedRubricTextSha256": receipt.get("systemPromptHash")}
            or observed.get("modelLabel") not in labels
            or (astra_62 and (observed.get("effortLabel") != "Max"
                or type(observed.get("effortIsTop")) is not bool
                or observed.get("delegated", False) is not False))
            or (not astra_62 and observed.get("effortIsTop") is not True)
            or not isinstance(observed.get("effortLabel"), str) or not observed["effortLabel"].strip()
            or observed.get("source") != "visible-ui"
            or not re.fullmatch(r"[0-9a-f]{64}", str(observed.get("evidenceSha256", "")))
            or not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("rawCaptureSha256", "")))
            or "backendAlias" not in observed or "backendAliasVisibleText" not in observed):
        raise ValueError("ChatGPT receipt requires observed UI family/effort and retained evidence")
    alias, visible = observed["backendAlias"], observed["backendAliasVisibleText"]
    # GPT-6's displayed family label cannot establish an API snapshot. An alias
    # may be retained only when the actual alias itself was visibly displayed.
    if not (alias is visible is None) and (not isinstance(alias, str) or not alias.strip() or visible != alias):
        raise ValueError("Backend alias must remain unknown unless visibly displayed")


def compose_chatgpt_message(protocol, reviewer, dimension_prompt):
    """Visible first user message; never claims control of ChatGPT system role."""
    return reviewer["systemPrompt"] + "\n\n" + dimension_prompt + "\n\n" + json.dumps(
        protocol["outputSchema"], sort_keys=True, ensure_ascii=True)


class _ExecutionArtifactAudit:
    """A fresh snapshot of shared inputs for one immediate result-count pass.

    Callers keep this local to one pass. Captures and packet image bytes are
    still checked for every answer; a later pass reloads the shared inputs.
    """
    def __init__(self, root, protocol, packets=None):
        self.root = Path(root).resolve()
        self.protocol = protocol
        validate_protocol_execution(protocol)
        try:
            self.packets = (json.loads((self.root / "packets/index.json").read_bytes())
                            if packets is None else packets)
            preflight = json.loads((self.root / "preflight.json").read_bytes())
        except (OSError, UnicodeError, ValueError) as error:
            raise ValueError("Frozen ChatGPT packet/preflight input is missing or unreadable") from error
        if (not isinstance(self.packets, dict) or not isinstance(preflight, dict)
                or preflight.get("passed") is not True
                or preflight.get("protocolSha256") != _value_sha(protocol)
                or preflight.get("packetIndexSha256") != _value_sha(self.packets)):
            raise ValueError("Frozen ChatGPT packet/preflight input changed")


def execution_artifact_audit(root, protocol, packets=None):
    """Validate shared frozen inputs once; never cache this across result calls."""
    if "reviewExecution" not in protocol:
        return None
    return _ExecutionArtifactAudit(root, protocol, packets)


def validate_execution_artifacts(root, protocol, assignment, reviewer, packet, receipt, answer, *, audit=None):
    """Recheck retained capture bytes and exact frozen inputs before save/count.

    This verifies integrity and consistency of evidence from a supported visible
    UI collector. It does not authenticate a provider from arbitrary user-made
    files, and no collector is implemented here. UI evidence is a retained DOM
    observation, not a declaration copied from the frozen request.
    """
    if "reviewExecution" not in protocol:
        return
    validate_execution_receipt(receipt, protocol)
    if audit is None:
        audit = execution_artifact_audit(root, protocol)
    elif (not isinstance(audit, _ExecutionArtifactAudit)
            or audit.root != Path(root).resolve() or audit.protocol is not protocol):
        raise ValueError("ChatGPT input audit belongs to another root or protocol")
    key = assignment["assignmentId"]
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
        raise ValueError("Invalid execution assignment path")
    workspace = Path(root) / "execution" / key
    try:
        frozen_packet = (Path(root) / packet["file"]).read_bytes()
        raw = (workspace / "raw-response.txt").read_bytes()
        ui_raw = (workspace / "ui-evidence.json").read_bytes()
        image = (workspace / "pair.png").read_bytes()
        prompt_raw = (workspace / "prompt.txt").read_bytes()
        system_raw = (workspace / "system.txt").read_bytes()
        message_raw = (workspace / "message.txt").read_bytes()
        captured_answer = json.loads(raw.decode("utf-8"))
        ui = json.loads(ui_raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        raise ValueError("Saved ChatGPT raw/UI/input capture is missing or unreadable") from error
    observed = receipt["observedExecution"]
    expected_observed = {k: v for k, v in observed.items() if k != "evidenceSha256"}
    if (audit.packets.get(key) != packet or _sha(frozen_packet) != packet["imageSha256"]
            or _sha(raw) != receipt["rawCaptureSha256"] or _sha(ui_raw) != observed["evidenceSha256"]
            or captured_answer != answer or _value_sha(captured_answer) != _value_sha(answer)
            or not isinstance(ui, dict)
            or ui.get("observedExecution") != expected_observed
            or ui.get("assistantText") != raw.decode("utf-8")
            or ui.get("threadId") != receipt.get("threadId")
            or not receipt.get("threadId")
            or ui.get("temporaryChat") is not True
            or type(ui.get("priorMessagesVisible")) is not int or ui["priorMessagesVisible"] != 0
            or ui.get("toolUseObserved") is not False
            or ui.get("attachmentState") != "uploaded"
            or ui.get("visibleModelText") != observed["modelLabel"]
            or ui.get("visibleEffortText") != observed["effortLabel"]
            or ui.get("instructionDelivery") != receipt["instructionDelivery"]):
        raise ValueError("Saved ChatGPT capture differs from answer or observed UI evidence")
    expected_prompt = reviewer["reviewPrompt"]
    if "evidence" in assignment:
        expected_prompt += "\n\n" + protocol["evidenceInstruction"] + "\n" + json.dumps(
            assignment["evidence"], sort_keys=True, ensure_ascii=True)
    expected_message = compose_chatgpt_message(protocol, reviewer, expected_prompt)
    expected = {"userMessageSha256": _sha(expected_message.encode("utf-8")), "imageSha256": packet["imageSha256"], "promptHash": reviewer["promptHash"],
                "systemPromptHash": reviewer["systemPromptHash"],
                "deliveryPromptHash": _sha(expected_prompt.encode("utf-8"))}
    if "evidence" in assignment:
        expected["evidenceSha256"] = _sha(json.dumps(
            assignment["evidence"], sort_keys=True, separators=(",", ":")).encode())
    if (_sha(image) != expected["imageSha256"]
            or prompt_raw != expected_prompt.encode("utf-8")
            or message_raw != expected_message.encode("utf-8")
            or ui.get("userMessageText") != expected_message
            or system_raw != reviewer["systemPrompt"].encode("utf-8")
            or _sha(system_raw) != expected["systemPromptHash"]
            or _sha(reviewer["reviewPrompt"].encode("utf-8")) != expected["promptHash"]
            or any(receipt.get(k) != v or ui.get("delivery", {}).get(k) != v for k, v in expected.items())
            or any(assignment.get(k) != expected[k] for k in ("deliveryPromptHash", "evidenceSha256") if k in assignment)):
        raise ValueError("Saved ChatGPT attachment/prompt differs from frozen input")
