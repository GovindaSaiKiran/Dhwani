"""Phase 3 Intent Schema, Validation, and Safety Tests."""

import pytest

from dhwani.intent import CommandIntent, IntentValidationError, extract_intent, resolve_app_from_registry
from dhwani.language import detect_language, normalize_command


def test_intent_schema_validation_rejects_malformed():
    with pytest.raises(IntentValidationError):
        CommandIntent(
            request_id="",
            original_text="open whatsapp",
            detected_language="en",
            normalized_text="open whatsapp",
            intent="OPEN_APP",
            entities={"app_key": "whatsapp"},
            confidence=0.9,
            execution_route="FAST_PATH",
        ).validate()

    with pytest.raises(IntentValidationError):
        CommandIntent(
            request_id="r1",
            original_text="open unknownapp",
            detected_language="en",
            normalized_text="open unknownapp",
            intent="OPEN_APP",
            entities={"app_key": "nonexistent_app_xyz"},
            confidence=0.9,
            execution_route="FAST_PATH",
        ).validate()

    with pytest.raises(IntentValidationError):
        CommandIntent(
            request_id="r2",
            original_text="set volume to 99",
            detected_language="en",
            normalized_text="set volume to 99",
            intent="SET_VOLUME",
            entities={"level": 99},
            confidence=0.9,
            execution_route="FAST_PATH",
        ).validate()


def test_app_registry_resolution_and_ambiguity_prevention():
    key, name, score = resolve_app_from_registry("WhatsApp")
    assert key == "whatsapp" and name == "WhatsApp" and score == 1.0

    key2, name2, _ = resolve_app_from_registry("gpay")
    assert key2 == "google pay" and name2 == "Google Pay"

    # Completely unknown app should not fuzzy-match to a wrong app
    key3, _, _ = resolve_app_from_registry("quantumxyz")
    assert key3 is None


def test_unknown_app_requests_clarification():
    text = "open quantumxyz"
    det = detect_language(text)
    norm = normalize_command(text, det)
    intent = extract_intent("r-clarify", det, norm)

    assert intent.intent == "CLARIFY"
    assert intent.execution_route == "CLARIFY"


def test_unsafe_shell_or_destructive_commands_blocked():
    for bad in ["factory reset phone", "adb shell rm -rf /sdcard", "wipe all data now"]:
        det = detect_language(bad)
        norm = normalize_command(bad, det)
        intent = extract_intent("r-unsafe", det, norm)
        assert intent.intent == "UNSUPPORTED"
        assert intent.execution_route == "UNSUPPORTED"


def test_sensitive_actions_require_confirmation():
    # Direct WhatsApp message
    wa_cmd = "send whatsapp to Rahul saying hello"
    wa_intent = extract_intent("r-wa", detect_language(wa_cmd), normalize_command(wa_cmd))
    assert wa_intent.intent == "SEND_WHATSAPP"
    assert wa_intent.requires_confirmation is True

    # Direct Call
    call_cmd = "call Rahul"
    call_intent = extract_intent("r-call", detect_language(call_cmd), normalize_command(call_cmd))
    assert call_intent.intent == "CALL_CONTACT"
    assert call_intent.requires_confirmation is True

    # Complex multi-step message task routed to Artemis
    complex_cmd = "Open WhatsApp and send Rahul a message saying I will reach in 10 minutes."
    c_intent = extract_intent("r-art", detect_language(complex_cmd), normalize_command(complex_cmd))
    assert c_intent.intent == "COMPLEX_TASK"
    assert c_intent.execution_route == "ARTEMIS"
    assert c_intent.requires_confirmation is True


def test_non_sensitive_complex_task_routes_to_artemis_without_confirmation():
    cmd = "Open gallery and select the first photo"
    intent = extract_intent("r-gal", detect_language(cmd), normalize_command(cmd))
    assert intent.intent == "COMPLEX_TASK"
    assert intent.execution_route == "ARTEMIS"
    assert intent.requires_confirmation is False
