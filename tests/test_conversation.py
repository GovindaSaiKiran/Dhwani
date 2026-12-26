"""Checkpoint 9-10 Conversational Intelligence, Multi-Turn Context, Safety, Voice & WebUI Tests."""

import subprocess
import time

import sarvam_bridge as gb
import web_ui
from dhwani.adb_service import ADBService
from dhwani.audio_capture import CaptureResult
from dhwani.dialogue_state import (
    DialogueStateManager,
    PendingTask,
    PendingTaskStatus,
    PreferenceMemoryStore,
    sanitize_conversation_text,
)
from dhwani.llm_client import DhwaniLLMClient, LLMResponse
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.voice_session import VoiceSessionManager


def _make_adb_stub():
    wa_calls = []

    def _runner(cmd, capture_output=True, text=True, check=False, env=None, timeout=5.0):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nemulator-5554 device model:Pixel\n", "")
        if "api.whatsapp.com/send" in joined:
            wa_calls.append(joined)
            return subprocess.CompletedProcess(cmd, 0, "Starting: Intent", "")
        if "pm path com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/wa.apk", "")
        if "monkey -p com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Events injected: 1", "")
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    return ADBService(adb_bin="adb", runner=_runner), wa_calls


def test_dialogue_state_isolation_expiry_stale_guard_and_privacy():
    dm = DialogueStateManager(max_turns=6)
    c1 = dm.get_context("conv-1", user_id="user-A")
    c2 = dm.get_context("conv-2", user_id="user-A")
    c3 = dm.get_context("conv-1", user_id="user-B")

    dm.record_turn_pair(c1, "My OTP is 492811 for bank", "I will not save your OTP.", "en-IN", "CHAT", topic="security")
    assert "[SENSITIVE_REDACTED]" in c1.turns[0].text
    assert len(c2.turns) == 0 and len(c3.turns) == 0

    # Stale generation guard rejects out-of-order async write
    stale_gen = c1.generation
    dm.record_turn_pair(c1, "Hi", "Hello", "en-IN", "CHAT")
    assert dm.update_pending_task(c1, PendingTask(request_id="old", intent="TEST"), expected_generation=stale_gen) is False

    # Pending task expiration
    expired_pt = PendingTask(
        request_id="exp-1",
        intent="SEND_WHATSAPP",
        status=PendingTaskStatus.COLLECTING_INFORMATION,
        expires_at=time.time() - 5.0,
    )
    c2.pending_task = expired_pt
    assert c2.active_pending_task() is None
    assert expired_pt.status == PendingTaskStatus.EXPIRED


def test_preference_store_requires_explicit_consent(tmp_path):
    store = PreferenceMemoryStore(tmp_path / "prefs.json")
    ok, _, msg = store.update_preferences({"preferred_voice": "Avinash"}, user_id="elder-1", consented=False)
    assert ok is False
    assert "consent" in msg.lower()

    ok2, saved, _ = store.update_preferences(
        {"preferred_language": "te-IN", "accessibility_mode": "low_vision"},
        user_id="elder-1",
        consented=True,
    )
    assert ok2 is True
    assert saved["accessibility_mode"] == "low_vision"

    cleared = store.clear_preferences(user_id="elder-1")
    assert cleared["consent_granted"] is False


def test_multi_turn_slot_collection_pronoun_and_chat_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("DHWANI_DISABLE_LLM", "1")
    adb, wa_calls = _make_adb_stub()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
        preference_store=PreferenceMemoryStore(tmp_path / "prefs.json"),
    )
    pipe.memory.save_contact("rahul", "+919876543210")

    # 1. Ordinary Telugu greeting must NEVER invoke ADB/Artemis
    r_chat = pipe.process_turn("నమస్తే ధ్వని", conversation_id="conv-t", selected_device="emulator-5554")
    assert r_chat["status"] == "chat"
    assert r_chat["execution_route"] == "CONVERSATION"
    assert len(wa_calls) == 0

    # 2. Unrelated "సరే" during general chat must NOT execute anything
    r_ok = pipe.process_turn("సరే", conversation_id="conv-t", selected_device="emulator-5554")
    assert len(wa_calls) == 0

    # 3. Incomplete WhatsApp request -> collects missing message slot in Telugu
    r1 = pipe.process_turn("రాహుల్ కి వాట్సాప్ మెసేజ్ పంపాలి", conversation_id="conv-t", selected_device="emulator-5554")
    assert r1["status"] == "clarification_needed"
    assert "రాహుల్" in r1["conversational_reply"] or "Rahul" in r1["conversational_reply"]
    assert len(wa_calls) == 0

    # 4. User provides message -> moves to explicit confirmation (still NOT sent yet!)
    r2 = pipe.process_turn("నేను ఇంటికి వస్తున్నాను", conversation_id="conv-t", selected_device="emulator-5554")
    assert r2["status"] == "waiting_for_confirmation"
    assert len(wa_calls) == 0

    # 5. User approves ONLY this bound confirmation -> sends WhatsApp via ADB!
    r3 = pipe.process_turn("అవును", conversation_id="conv-t", selected_device="emulator-5554")
    assert r3["status"] == "completed"
    assert len(wa_calls) == 1

    # 6. Follow-up pronoun "అతనికి కాల్ చెయ్యి" resolves "Rahul" from short-term memory -> asks confirmation
    r4 = pipe.process_turn("అతనికి కాల్ చెయ్యి", conversation_id="conv-t", selected_device="emulator-5554")
    assert r4["status"] == "waiting_for_confirmation"
    assert "Rahul" in r4["conversational_reply"]


def test_llm_backed_chat_vs_fast_path_bypass(tmp_path, monkeypatch):
    monkeypatch.delenv("DHWANI_DISABLE_LLM", raising=False)
    llm_calls = []

    class FakeLLM(DhwaniLLMClient):
        def is_configured(self):
            return True

        def generate_json(self, system_prompt, user_prompt, **kwargs):
            llm_calls.append(user_prompt)
            return LLMResponse(
                ok=True,
                text="{}",
                parsed_json={
                    "decision_type": "INFORMATION_REQUEST",
                    "topic": "health_info",
                    "response_text": "విటమిన్ సి నిమ్మకాయ, ఉసిరి, నారింజ పండ్లలో బాగా ఉంటుంది.",
                    "intent_name": None,
                    "action_command": None,
                    "entities": {},
                    "missing_entities": [],
                    "requires_confirmation": False,
                },
                provider="mock",
                model="mock-flash",
                latency_ms=12.0,
            )

    adb, _ = _make_adb_stub()
    pipe = DhwaniPipeline(
        adb_service=adb,
        llm_client=FakeLLM(),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
        preference_store=PreferenceMemoryStore(tmp_path / "prefs.json"),
    )

    # Clear deterministic fast command bypasses LLM completely (0 LLM calls)
    r_fast = pipe.process_turn("వాట్సాప్ తెరువు", conversation_id="c-fast", selected_device="emulator-5554")
    assert r_fast["status"] == "completed"
    assert len(llm_calls) == 0

    # General unseen Telugu info question uses FakeLLM and avoids ADB/Artemis
    r_info = pipe.process_turn("విటమిన్ సి వేటిలో ఉంటుంది?", conversation_id="c-fast", selected_device="emulator-5554")
    assert r_info["status"] == "chat"
    assert "నిమ్మకాయ" in r_info["conversational_reply"]
    assert len(llm_calls) == 1


def test_continuous_voice_conversation_prevents_tts_self_capture(tmp_path, monkeypatch):
    monkeypatch.setenv("DHWANI_DISABLE_LLM", "1")
    adb, _ = _make_adb_stub()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
        preference_store=PreferenceMemoryStore(tmp_path / "prefs.json"),
    )

    turn_transcripts = iter(["నమస్తే ధ్వని", "వాట్సాప్ తెరువు"])
    mic_states_during_play = []
    events = []
    sess = None

    class ConvAudio:
        def __init__(self):
            self.captures = 0

        def record_utterance(self, output_path, **kwargs):
            self.captures += 1
            if self.captures > 2:
                # Signal user stop cleanly after 2 conversational turns
                sess._stop_event.set()
                return CaptureResult(False, None, "stopped", duration_s=0.1, speech_detected=False)
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 600)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=0.6, speech_detected=True)

        def play_wav(self, audio_path, **kwargs):
            mic_states_during_play.append(sess._mic_active)
            return True, None

    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=ConvAudio(),
        stt_fn=lambda path, lang="en-IN": gb.STTResult(
            True, "recognized", transcript=next(turn_transcripts), language_code="te-IN", latency_ms=20.0
        ),
        tts_fn=lambda text, output_path, lang="te-IN", voice="Lakshmi": (
            open(output_path, "wb").write(b"RIFF" + b"\x02" * 400),
            gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=404, latency_ms=15.0),
        )[1],
        emit_event=lambda n, p: events.append((n, p)),
        work_dir=tmp_path,
    )

    ok, _ = sess.start_session(lang="te-IN", selected_device="emulator-5554", conversation_mode=True, conversation_id="vconv-1")
    assert ok is True
    sess._worker_thread.join(timeout=8.0)

    assert len(mic_states_during_play) == 2
    assert all(m is False for m in mic_states_during_play), "Mic must be OFF during TTS playback to prevent self-capture!"
    assert any(n == "conversation_session_state" and p.get("active") is True for n, p in events)
    assert any(n == "conversation_session_state" and p.get("active") is False for n, p in events)


def test_webui_conversational_accessibility_and_preferences_endpoints(tmp_path):
    adb, _ = _make_adb_stub()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
        preference_store=PreferenceMemoryStore(tmp_path / "prefs.json"),
    )
    web_ui.pipeline = pipe
    client = web_ui.app.test_client()

    r_idx = client.get("/")
    html = r_idx.get_data(as_text=True)
    for token in ('aria-label="Dhwani Conversation"', 'role="log"', 'aria-live="polite"', 'btnConvMode', 'btnResetConv', 'btnSavePrefs'):
        assert token in html

    # Preference update requires consent
    r_no_consent = client.post("/api/preferences", json={"consent_granted": False, "preferred_voice": "Avinash"})
    assert r_no_consent.status_code == 400

    r_ok_consent = client.post("/api/preferences", json={"consent_granted": True, "accessibility_mode": "low_vision"})
    assert r_ok_consent.status_code == 200
    assert r_ok_consent.get_json()["preferences"]["accessibility_mode"] == "low_vision"

    r_reset = client.post("/api/conversation/reset", json={"conversation_id": "test-cid"})
    assert r_reset.status_code == 200
    assert r_reset.get_json()["ok"] is True
