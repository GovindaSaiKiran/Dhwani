"""Unit tests for Sarvam AI STT/TTS bridge, provider routing, Sarvam V2 chat LLM, and WebUI endpoint."""

from __future__ import annotations

import base64
import io
import wave

import pytest
import requests

import dhwani.voice_provider as vp
from dhwani.llm_client import DhwaniLLMClient
import sarvam_bridge as sb
import web_ui


def _make_wav_bytes(frames: bytes = b"\x00\x00" * 400, sample_rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(frames)
    return buf.getvalue()


class _FakeResp:
    def __init__(self, code: int, json_data=None, content: bytes = b""):
        self.status_code = code
        self._json = json_data
        self.content = content

    def json(self):
        if isinstance(self._json, Exception):
            raise self._json
        return self._json


def test_sarvam_language_and_speaker_mapping(monkeypatch):
    assert sb.to_sarvam_language_code("or-IN") == "od-IN"
    assert sb.to_sarvam_language_code("auto") == "unknown"
    assert sb.to_sarvam_language_code("te-IN") == "te-IN"
    assert sb.from_sarvam_language_code("od-IN") == "or-IN"
    assert sb.from_sarvam_language_code("unknown") == "en-IN"

    monkeypatch.delenv("SARVAM_TTS_MODEL", raising=False)
    monkeypatch.delenv("SARVAM_TTS_SPEAKER", raising=False)
    assert sb.resolve_speaker("Lakshmi") == "priya"
    assert sb.resolve_speaker("Shivani") == "simran"
    assert sb.resolve_speaker("Avinash") == "aditya"
    assert sb.resolve_speaker("Nalini") == "ishita"
    assert sb.resolve_speaker("Shubh") == "shubh"
    assert sb.resolve_speaker("nonexistent_voice") == "shubh"


def test_sarvam_stt_success_and_error_cases(tmp_path, monkeypatch):
    wav = tmp_path / "cmd.wav"
    wav.write_bytes(_make_wav_bytes())

    # Unconfigured key
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    r_unc = sb.transcribe_audio_detailed(str(wav), lang="te-IN")
    assert not r_unc.ok and r_unc.status == "unconfigured"

    monkeypatch.setenv("SARVAM_API_KEY", "sk_sarvam_test")
    monkeypatch.setenv("SARVAM_STT_MODE", "codemix")

    # Unsupported language
    r_unsup = sb.transcribe_audio_detailed(str(wav), lang="fr-FR")
    assert not r_unsup.ok and r_unsup.status == "unsupported_language"

    # Recognized Odia + verifies header, endpoint, od-IN mapping, and codemix mode
    captured = {}

    def _fake_ok(url, headers=None, files=None, data=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["data"] = data
        return _FakeResp(200, {"transcript": "ୟୁଟ୍ୟୁବ୍ ଖୋଲ", "language_code": "od-IN"})

    r_ok = sb.transcribe_audio_detailed(str(wav), lang="or-IN", http_post=_fake_ok)
    assert r_ok.ok and r_ok.status == "recognized"
    assert r_ok.transcript == "ୟୁଟ୍ୟୁବ୍ ଖୋଲ"
    assert r_ok.language_code == "or-IN"
    assert captured["url"] == sb.SARVAM_STT_ENDPOINT
    assert captured["headers"]["api-subscription-key"] == "sk_sarvam_test"
    assert captured["data"]["language_code"] == "od-IN"
    assert captured["data"]["model"] == "saaras:v4"
    assert captured["data"]["mode"] == "codemix"

    # Auto mode sends language_code=unknown and returns detected language
    r_auto = sb.transcribe_audio_detailed(
        str(wav),
        lang="auto",
        http_post=lambda url, **kw: _FakeResp(200, {"transcript": "open whatsapp", "language_code": "en-IN"}),
    )
    assert r_auto.ok and r_auto.language_code == "en-IN"

    # 5xx retries once and recovers
    calls = {"n": 0}

    def _flaky(url, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeResp(503)
        return _FakeResp(200, {"transcript": "hi", "language_code": "en-IN"})

    assert sb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=_flaky).ok
    assert calls["n"] == 2

    # Empty transcript, malformed JSON, timeout, HTTP 400
    assert sb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=lambda *a, **kw: _FakeResp(200, {"transcript": ""})).status == "empty_transcript"
    assert sb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=lambda *a, **kw: _FakeResp(200, ValueError("bad"))).status == "invalid_response"
    assert sb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=lambda *a, **kw: _FakeResp(400)).status == "http_error"

    def _timeout(*a, **kw):
        raise requests.exceptions.Timeout("boom")

    assert sb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=_timeout).status == "timeout"


def test_sarvam_tts_base64_multichunk_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "sk_sarvam_test")
    chunk1 = _make_wav_bytes(b"\x01\x00" * 200)
    chunk2 = _make_wav_bytes(b"\x02\x00" * 200)
    b64_1 = base64.b64encode(chunk1).decode("ascii")
    b64_2 = base64.b64encode(chunk2).decode("ascii")

    captured = {}

    def _ok_tts(url, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return _FakeResp(200, {"request_id": "req-1", "audios": [b64_1, b64_2]})

    out = tmp_path / "tts.wav"
    res = sb.synthesize_speech_detailed("నమస్కారం", output_path=str(out), lang="or-IN", voice="Lakshmi", http_post=_ok_tts)
    assert res.ok and res.status == "synthesized"
    assert res.language_code == "or-IN"
    assert res.voice == "priya"
    assert out.exists() and out.stat().st_size > len(chunk1)
    assert captured["url"] == sb.SARVAM_TTS_ENDPOINT
    assert captured["json"]["language_code"] == "od-IN"
    assert captured["json"]["speaker"] == "priya"
    assert captured["headers"]["api-subscription-key"] == "sk_sarvam_test"

    # Non-200 on non-default speaker retries with fallback 'shubh'
    speakers_seen = []

    def _fallback_tts(url, json=None, **kw):
        speakers_seen.append(json["speaker"])
        if json["speaker"] != "shubh":
            return _FakeResp(400)
        return _FakeResp(200, {"audios": [b64_1]})

    r_fb = sb.synthesize_speech_detailed("hello", output_path=str(tmp_path / "fb.wav"), lang="en-IN", voice="aditya", http_post=_fallback_tts)
    assert r_fb.ok and r_fb.voice == "shubh"
    assert speakers_seen == ["aditya", "shubh"]

    # Empty audio & bad base64 handled cleanly
    assert sb.synthesize_speech_detailed("hello", output_path=str(tmp_path / "e.wav"), lang="en-IN", http_post=lambda *a, **kw: _FakeResp(200, {"audios": []})).status == "empty_audio"
    assert sb.synthesize_speech_detailed("hello", output_path=str(tmp_path / "b.wav"), lang="en-IN", http_post=lambda *a, **kw: _FakeResp(200, {"audios": ["!!!not_base64!!!"]})).status == "invalid_response"


def test_voice_provider_selection_and_webui_endpoint(monkeypatch):
    monkeypatch.delenv("DHWANI_VOICE_PROVIDER", raising=False)
    monkeypatch.setenv("SARVAM_API_KEY", "sk_s")
    monkeypatch.setenv("GNANI_API_KEY", "sk_g")
    assert vp.get_active_provider() == "sarvam"

    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    assert vp.get_active_provider() == "gnani"

    monkeypatch.setenv("DHWANI_VOICE_PROVIDER", "sarvam")
    assert vp.get_active_provider() == "sarvam"
    status = vp.get_provider_status()
    assert status["provider"] == "sarvam" and status["stt_model"] == "saaras:v4"

    client = web_ui.app.test_client()
    resp = client.get("/api/voice/provider")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["provider"] == "sarvam"
    assert any(v["id"] == "priya" for v in data["voices"])


def test_llm_client_prefers_sarvam_v2_for_text(monkeypatch):
    monkeypatch.delenv("DHWANI_DISABLE_LLM", raising=False)
    monkeypatch.setenv("SARVAM_API_KEY", "sk_sarvam_chat")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPEN_ROUTER_API_KEY", raising=False)

    llm = DhwaniLLMClient()
    assert llm.is_configured()

    captured = {}

    def _fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _FakeResp(200, {"choices": [{"message": {"content": '{"reply": "నమస్కారం"}'}}]})

    monkeypatch.setattr(llm._http, "post", _fake_post)
    resp = llm.generate_json("Return JSON", "Say hi in Telugu")
    assert resp.ok
    assert resp.provider == "sarvam"
    assert resp.parsed_json == {"reply": "నమస్కారం"}
    assert captured["url"] == "https://api.sarvam.ai/v2/chat/completions"
    assert captured["headers"]["api-subscription-key"] == "sk_sarvam_chat"
    assert captured["json"]["model"] == "sarvam-105b-conversations"

    # Multimodal vision routes through Sarvam Token Factory (/v2) using gemma4
    vresp = llm.generate_multimodal_json("Locate button", "Find Send button", b"\x89PNGfake", mime_type="image/png")
    assert vresp.ok and vresp.provider == "sarvam" and vresp.model == "gemma4"
    assert isinstance(captured["json"]["messages"][1]["content"], list)
    assert captured["json"]["messages"][1]["content"][1]["type"] == "image_url"


def test_sarvam_translate_and_bulbul_v4_options(tmp_path, monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "sk_sarvam_test")
    captured = {}

    def _fake_translate(url, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return _FakeResp(200, {"translated_text": "WhatsApp open cheyyi"})

    ok, txt, err = sb.translate_text("వాట్సాప్ తెరువు", target_language_code="en-IN", http_post=_fake_translate)
    assert ok and err is None and txt == "WhatsApp open cheyyi"
    assert captured["url"] == sb.SARVAM_TRANSLATE_ENDPOINT
    assert captured["json"]["model"] == "mayura:v1"
    assert captured["json"]["source_language_code"] == "auto"

    # sarvam-translate:v1 requires explicit source language
    ok_bad, _, err_bad = sb.translate_text("hello", target_language_code="or-IN", model="sarvam-translate:v1", source_language_code="auto")
    assert not ok_bad and "explicit" in (err_bad or "")

    # bulbul:v4-flash forwards pitch and loudness and accepts persona speaker
    monkeypatch.setenv("SARVAM_TTS_MODEL", "bulbul:v4-flash")
    b64 = base64.b64encode(_make_wav_bytes()).decode("ascii")
    tts_cap = {}

    def _fake_v4_tts(url, json=None, **kw):
        tts_cap["json"] = json
        return _FakeResp(200, {"audios": [b64]})

    r_v4 = sb.synthesize_speech_detailed(
        "Hello",
        output_path=str(tmp_path / "v4.wav"),
        lang="en-IN",
        voice="simran_en_customer",
        pitch=0.2,
        loudness=1.2,
        http_post=_fake_v4_tts,
    )
    assert r_v4.ok and tts_cap["json"]["model"] == "bulbul:v4-flash"
    assert tts_cap["json"]["speaker"] == "simran_en_customer"
    assert tts_cap["json"]["pitch"] == 0.2
    assert tts_cap["json"]["loudness"] == 1.2

    # Keyterms capped at 50
    wav = tmp_path / "k.wav"
    wav.write_bytes(_make_wav_bytes())
    kt_cap = {}

    def _fake_stt(url, data=None, **kw):
        kt_cap["data"] = data
        return _FakeResp(200, {"transcript": "ok", "language_code": "en-IN"})

    assert sb.transcribe_audio_detailed(str(wav), lang="en-IN", keyterms=[f"t{i}" for i in range(60)], http_post=_fake_stt).ok
    assert len(kt_cap["data"]["keyterms"]) == 50


def test_spoken_confirmation_phrases_and_webui_voice_reply_button():
    from dhwani.conversation_engine import _match_confirmation_reply

    assert _match_confirmation_reply("Yes, proceed", "yes proceed") == "yes"
    assert _match_confirmation_reply("ok proceed", "ok proceed") == "yes"
    assert _match_confirmation_reply("అవును చేయండి", "అవును చేయండి") == "yes"
    assert _match_confirmation_reply("No, cancel", "no cancel") == "no"
    assert _match_confirmation_reply("వద్దు ఆపు", "వద్దు ఆపు") == "no"
    assert _match_confirmation_reply("open youtube instead", "open youtube instead") is None

    html = web_ui.app.test_client().get("/").get_data(as_text=True)
    assert 'id="btnConfirmVoice"' in html
    assert "voiceReplyConfirmation()" in html


def test_voice_only_permissions_read_screen_and_tap_control(tmp_path):
    import subprocess
    from dhwani.adb_service import ADBService
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline

    tapped_coords = []
    granted_cmds = []
    perm_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node index="0" text="" class="android.widget.FrameLayout" package="com.google.android.permissioncontroller" clickable="false" enabled="true" bounds="[0,0][1080,2400]">
        <node index="1" text="Allow WhatsApp to access your contacts?" class="android.widget.TextView" package="com.google.android.permissioncontroller" clickable="false" enabled="true" bounds="[80,900][1000,1040]" />
        <node index="2" text="While using the app" class="android.widget.Button" package="com.google.android.permissioncontroller" clickable="true" enabled="true" bounds="[100,1150][980,1270]" />
        <node index="3" text="Only this time" class="android.widget.Button" package="com.google.android.permissioncontroller" clickable="true" enabled="true" bounds="[100,1290][980,1410]" />
        <node index="4" text="Don't allow" class="android.widget.Button" package="com.google.android.permissioncontroller" clickable="true" enabled="true" bounds="[100,1430][980,1550]" />
      </node>
    </hierarchy>"""

    def _adb(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-perm device model:Pixel\n", "")
        if "wm size" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Physical size: 1080x2400", "")
        if "dumpsys activity activities" in joined or "dumpsys window" in joined:
            return subprocess.CompletedProcess(cmd, 0, "mResumedActivity: com.google.android.permissioncontroller/.PermissionController", "")
        if "uiautomator dump" in joined:
            return subprocess.CompletedProcess(cmd, 0, perm_xml if "cat " in joined else "UI hierchary dumped", "")
        if "cat /sdcard/dhwani_ui_dump.xml" in joined:
            return subprocess.CompletedProcess(cmd, 0, perm_xml, "")
        if "input tap" in joined:
            tapped_coords.append(joined)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if "pm path com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/wa.apk", "")
        if "pm grant com.whatsapp" in joined:
            granted_cmds.append(joined)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb),
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )

    # 1. Read screen aloud
    r_read = pipe.process_turn("read screen", conversation_id="acc1", selected_device="em-perm", language_hint="en-IN")
    assert r_read["status"] == "completed"
    assert "While using the app" in r_read["message"]

    # 2. Allow permission by voice -> taps 'While using the app' (540, 1210)
    r_allow = pipe.process_turn("while using the app", conversation_id="acc1", selected_device="em-perm", language_hint="en-IN")
    assert r_allow["status"] == "completed"
    assert any("540 1210" in c for c in tapped_coords)

    # 3. Tap 'Only this time' via voice control
    tapped_coords.clear()
    r_once = pipe.process_turn("only this time", conversation_id="acc1", selected_device="em-perm", language_hint="en-IN")
    assert r_once["status"] == "completed"
    assert any("540 1350" in c for c in tapped_coords)

    # 4. Grant runtime permissions for WhatsApp by voice
    r_grant = pipe.process_turn("grant permissions for whatsapp", conversation_id="acc1", selected_device="em-perm", language_hint="en-IN")
    assert r_grant["status"] == "completed"
    assert len(granted_cmds) >= 5


def test_telugu_evening_alarm_flipkart_sofa_search_and_chinna_wake(tmp_path, monkeypatch):
    import subprocess
    from dhwani.adb_service import ADBService
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline
    from dhwani.wake_word import strip_wake_word_prefix

    adb_cmds = []
    flipkart_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node index="0" text="" class="android.widget.FrameLayout" package="com.flipkart.android" clickable="false" enabled="true" bounds="[0,0][1080,2400]">
        <node index="1" text="Bharat Lifestyle Fabric 3 Seater Sofa ₹12,499" class="android.widget.TextView" package="com.flipkart.android" clickable="true" enabled="true" bounds="[40,500][1040,700]" />
        <node index="2" text="Sleepyhead Kiki 3 Seater Sofa ₹14,299" class="android.widget.TextView" package="com.flipkart.android" clickable="true" enabled="true" bounds="[40,740][1040,940]" />
      </node>
    </hierarchy>"""

    def _adb(cmd, **kwargs):
        joined = " ".join(cmd)
        adb_cmds.append(joined)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device\n", "")
        if "wm size" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Physical size: 1080x2400", "")
        if "dumpsys activity activities" in joined or "dumpsys window" in joined:
            return subprocess.CompletedProcess(cmd, 0, "mResumedActivity: com.flipkart.android/.Main", "")
        if "uiautomator dump" in joined:
            return subprocess.CompletedProcess(cmd, 0, flipkart_xml if "cat " in joined else "UI hierchary dumped", "")
        if "cat /sdcard/dhwani_ui_dump.xml" in joined:
            return subprocess.CompletedProcess(cmd, 0, flipkart_xml, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb),
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )

    # 1. Evening 6 PM alarm in Tenglish -> HOUR 18 (not 6!), SKIP_UI true
    r_alm = pipe.process_turn("Repu sayantram 6 gantalu-ku alarm pettu.", conversation_id="j1", selected_device="em-1", language_hint="te-IN")
    assert r_alm["status"] == "completed"
    assert any("HOUR 18" in c and "SKIP_UI true" in c for c in adb_cmds)

    # 2. Flipkart compound sofa search -> searches 'sofa under 15000' and reads visible products
    monkeypatch.setattr("dhwani.pipeline.time.sleep", lambda *_a: None)
    r_fk = pipe.process_turn("Naa phonelo okasari Flipkart open chesi 15000 lopu oka manchi sofa choosi pettava?", conversation_id="j2", selected_device="em-1", language_hint="te-IN")
    assert r_fk["status"] == "completed"
    assert r_fk["intent"]["intent"] == "SEARCH_FLIPKART"
    assert "sofa" in r_fk["intent"]["entities"]["query"].lower() and "15000" in r_fk["intent"]["entities"]["query"]
    assert any("flipkart.com/search?q=sofa+under+15000" in c for c in adb_cmds)
    assert "12,499" in r_fk["message"]

    # 3. Wake word 'Hey Chinna' / 'Chinna' prefix stripping
    assert strip_wake_word_prefix("Hey Chinna, open WhatsApp", wake_word="chinna") == (True, "open WhatsApp")
    assert strip_wake_word_prefix("Chinna", wake_word="chinna") == (True, "")
    assert strip_wake_word_prefix("చిన్నా వాట్సాప్ తెరువు", wake_word="chinna") == (True, "వాట్సాప్ తెరువు")

    # 4. Close all background apps in Tenglish -> CLEAR_BACKGROUND_APPS
    r_bg = pipe.process_turn("Background apps anni close cheshava?", conversation_id="j3", selected_device="em-1", language_hint="te-IN")
    assert r_bg["status"] == "completed"
    assert r_bg["intent"]["intent"] == "CLEAR_BACKGROUND_APPS"
    assert any("am kill-all" in c for c in adb_cmds)

    # 5. Bluetooth HFP warmup jump ([25 RMS cal] -> speech -> [188 RMS tail]) still endpoints fast
    from dhwani.audio_capture import VADConfig, VADProcessor
    rng = __import__("numpy").random.default_rng(11)
    vad = VADProcessor(VADConfig())
    for _ in range(6):
        vad.process_chunk(rng.normal(0, 25, 1600).astype("int16"))
    for _ in range(10):
        vad.process_chunk(rng.normal(0, 1200, 1600).astype("int16"))
    stopped_bt = any(vad.process_chunk(rng.normal(0, 188, 1600).astype("int16")) for _ in range(15))
    assert stopped_bt and vad.stop_reason == "endpoint_detected"


def test_compound_app_commands_execute_all_steps_not_just_open_app(tmp_path):
    import subprocess
    from dhwani.adb_service import ADBService
    from dhwani.autonomous_executor import AutonomousTrace
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline

    def _adb(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device\n", "")
        if "pm path" in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/calc.apk", "")
        if "monkey" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Events injected: 1", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb),
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )
    seen_goals = []

    def _fake_autonomous(**kwargs):
        seen_goals.append(kwargs.get("goal_text", ""))
        return AutonomousTrace(
            request_id=kwargs.get("request_id", "r1"),
            device_serial="em-1",
            goal=kwargs.get("goal_text", ""),
            status="completed",
            message="100 + 200 = 300.",
            completed_outcomes=["100 + 200 = 300"],
        )

    pipe.autonomous.run_goal = _fake_autonomous
    r = pipe.process_turn(
        "Calculator open chesi 100 plus 200 antha okasari answer cheppava?",
        conversation_id="calc_mt",
        selected_device="em-1",
        language_hint="en-IN",
    )
    assert r["status"] == "completed"
    assert r["execution_route"] in {"ARTEMIS", "HYBRID"}
    assert seen_goals and "100 plus 200" in seen_goals[0]
    assert "300" in r["message"]


def test_goal_planner_and_executor_batched_calculator_sequence():
    from types import SimpleNamespace
    from dhwani.autonomous_executor import AutonomousUIExecutor
    from dhwani.goal_planner import UniversalGoalPlanner
    from dhwani.ui_perception import UIUnderstanding

    planner = UniversalGoalPlanner(llm_client=SimpleNamespace(is_configured=lambda: False))
    calc_understanding = UIUnderstanding(
        interactive_labels=["1", "2", "0", "Plus", "Equal"],
        visible_text_blocks=["0"],
        accessibility_quality="high",
    )
    calc_snap = SimpleNamespace(
        package_name="com.sec.android.app.popupcalculator",
        foreground_package="com.sec.android.app.popupcalculator",
        elements=[],
        raw_xml_hash="calc-hash-0",
        hierarchy_hash="calc-hash-0",
        screenshot_path=None,
        sensitive_screen=False,
        summary_dict=lambda: {"foreground_package": "com.sec.android.app.popupcalculator", "elements": 0},
        understanding=calc_understanding,
    )
    step = planner.plan_next_step(
        step_index=1,
        goal_text="Calculator open chesi 100 plus 200 antha okasari answer cheppava?",
        normalized_text="open calculator and calculate 100 plus 200",
        ui_snapshot=calc_snap,
        inventory_catalog=[],
        action_history=[],
    )
    assert step.execution_method == "UI_TAP_SEQUENCE"
    assert step.parameters["sequence"] == ["1", "0", "0", "+", "2", "0", "0", "="]
    assert step.parameters["read_after"] is True

    tapped = []
    coords_by_label = {
        "1": (100, 500),
        "0": (200, 600),
        "2": (200, 500),
        "plus": (400, 500),
        "equal": (400, 700),
    }
    snaps = [
        calc_snap,
        SimpleNamespace(
            package_name="com.sec.android.app.popupcalculator",
            foreground_package="com.sec.android.app.popupcalculator",
            elements=[],
            raw_xml_hash="calc-hash-1",
            hierarchy_hash="calc-hash-1",
            screenshot_path=None,
            sensitive_screen=False,
            summary_dict=lambda: {"foreground_package": "com.sec.android.app.popupcalculator", "elements": 0},
            understanding=UIUnderstanding(
                visible_text_blocks=["300"],
                spoken_summary_en="300",
                accessibility_quality="high",
            ),
        ),
    ]

    def _fake_adb_run(cmd, **kwargs):
        if len(cmd) >= 5 and cmd[:3] == ["shell", "input", "tap"]:
            tapped.append((int(cmd[3]), int(cmd[4])))
        return SimpleNamespace(ok=True, stdout="", stderr="")

    fake_adb = SimpleNamespace(
        inventory=SimpleNamespace(get_launchable_catalog=lambda serial, limit=80: []),
        send_keyevent=lambda *a, **k: SimpleNamespace(ok=True, message="ok"),
        run=_fake_adb_run,
    )

    class _FakeUI:
        adb = fake_adb
        llm = None

        def observe_ui(self, *a, **k):
            return snaps[0] if len(tapped) == 0 else snaps[1]

        def find_elements(self, snap, query="", only_interactive=False):
            pt = coords_by_label.get(query.lower())
            if pt:
                return [(1.0, SimpleNamespace(center=pt))]
            return []

        def invalidate_observation(self, *a, **k):
            return None

    executor = AutonomousUIExecutor(adb_service=fake_adb, ui_engine=_FakeUI(), planner=planner)
    trace = executor.run_goal(
        request_id="calc-seq-1",
        serial="em-1",
        goal_text="Calculator open chesi 100 plus 200 antha okasari answer cheppava?",
        normalized_text="open calculator and calculate 100 plus 200",
        lang="en-IN",
    )
    assert trace.status == "completed"
    assert tapped == [
        coords_by_label["1"],
        coords_by_label["0"],
        coords_by_label["0"],
        coords_by_label["plus"],
        coords_by_label["2"],
        coords_by_label["0"],
        coords_by_label["0"],
        coords_by_label["equal"],
    ]
    assert "300" in trace.message


def test_read_notifications_redacts_otp_and_parses_records(tmp_path):
    import subprocess
    from dhwani.adb_service import ADBService
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline

    fake_dumpsys = """
    NotificationRecord(0x111 pkg=com.android.systemui user=UserHandle{0}
      android.title=String (Charging this device via USB)
      android.text=String (Tap for more options)
    )
    NotificationRecord(0x222 pkg=com.whatsapp user=UserHandle{0}
      android.title=String (Amma)
      android.text=String (Call me when you reach home)
    )
    NotificationRecord(0x333 pkg=com.google.android.apps.messaging user=UserHandle{0}
      android.title=String (HDFC Bank)
      android.text=String (Your verification OTP code is 482910 for login)
    )
    """

    def _adb(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device\n", "")
        if "dumpsys notification" in joined:
            return subprocess.CompletedProcess(cmd, 0, fake_dumpsys, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb),
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )
    r = pipe.process_turn(
        "Read my recent notifications",
        conversation_id="notif_1",
        selected_device="em-1",
        language_hint="en-IN",
    )
    assert r["status"] == "completed"
    assert "Amma" in r["message"]
    assert "Call me when you reach home" in r["message"]
    assert "Charging this device" not in r["message"]
    assert "482910" not in r["message"]
    assert "[REDACTED OTP]" in r["message"]


def test_tenglish_whatsapp_and_youtube_search_exact_intent_routing(tmp_path):
    import subprocess
    from dhwani.adb_service import ADBService
    from dhwani.daily_workflows import parse_daily_life_intent
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline
    from dhwani.ui_engine import GenericUIEngine, UIElement, UIStateSnapshot

    wa_parsed = parse_daily_life_intent(
        "okasari WhatsApp open chey. WhatsApp open chesi akkada Dhanush ane contact ki hi ani message pettu.",
        "okasari whatsapp open chey whatsapp open chesi akkada dhanush ane contact ki hi ani send message",
    )
    assert wa_parsed is not None
    assert wa_parsed["intent"] == "SEND_WHATSAPP"
    assert wa_parsed["entities"]["target"].lower() == "dhanush"
    assert wa_parsed["entities"]["message"].lower() == "hi"
    assert wa_parsed["requires_confirmation"] is True

    yt_parsed = parse_daily_life_intent(
        "Naa phonelo YouTube open chesi best smartphone under 20000 ani vetuku.",
        "naa phonelo youtube open chesi best smartphone under 20000 ani vetuku",
    )
    assert yt_parsed is not None
    assert yt_parsed["intent"] == "YOUTUBE_CONTROL"
    assert yt_parsed["entities"]["query"] == "best smartphone under 20000"
    assert yt_parsed["entities"]["autoplay"] is False

    # Tighter fuzzy threshold prevents tapping unrelated controls like 'Share' for 'Search'
    snap = UIStateSnapshot(
        device_serial="em-1",
        foreground_package="com.whatsapp",
        foreground_activity="Main",
        elements=[
            UIElement(
                index=0,
                text="Share",
                content_desc="Share",
                resource_id="",
                class_name="android.widget.Button",
                package_name="com.whatsapp",
                clickable=True,
                long_clickable=False,
                scrollable=False,
                editable=False,
                enabled=True,
                checked=False,
                password=False,
                bounds=(0, 0, 100, 100),
                center=(50, 50),
            )
        ],
        hierarchy_hash="h1",
        hierarchy_available=True,
        accessibility_available=True,
        sensitive_screen=False,
        sensitive_reason="",
        screenshot_path=None,
    )
    assert GenericUIEngine.find_elements(snap, query="Search") == []

    # Pipeline resolves Dhanush from saved contacts cleanly without wandering
    adb_cmds = []

    def _adb(cmd, **kwargs):
        joined = " ".join(cmd)
        adb_cmds.append(joined)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb),
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )
    pipe.memory.save_contact("Dhanush", "+919876543210")
    r_wait = pipe.process_turn(
        "okasari WhatsApp open chey. WhatsApp open chesi akkada Dhanush ane contact ki hi ani message pettu.",
        conversation_id="wa_1",
        selected_device="em-1",
        language_hint="te-IN",
    )
    assert r_wait["status"] == "waiting_for_confirmation"
    r_go = pipe.confirm_pending("Yes")
    assert r_go["status"] == "completed"
    assert any("api.whatsapp.com/send" in c and "919876543210" in c for c in adb_cmds)


def test_per_step_spoken_and_ui_acknowledgements_in_voice_session(tmp_path):
    import subprocess
    from types import SimpleNamespace
    from types import SimpleNamespace
    import sarvam_bridge as sb
    from dhwani.adb_service import ADBService
    from dhwani.audio_capture import AudioManager, CaptureResult
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline
    from dhwani.voice_session import VoiceSessionManager

    stdout = "List of devices attached\nem-1 device\n"

    def _adb(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        if "dumpsys battery" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Current Battery Service state:\n  level: 82\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class FakeAudio(AudioManager):
        def __init__(self):
            super().__init__()
            self.played = []

        def record_utterance(self, output_path, **kwargs):
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 1024)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=0.9, speech_detected=True)

        def play_wav(self, audio_path, **kwargs):
            self.played.append(audio_path)
            return True, None

    events = []
    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb),
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )
    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=FakeAudio(),
        stt_fn=lambda p, lang="en-IN": sb.STTResult(
            True,
            "recognized",
            transcript="Turn on flashlight and check battery",
            language_code=lang,
            latency_ms=40.0,
        ),
        tts_fn=lambda text, output_path, lang="en-IN", voice="priya": (
            open(output_path, "wb").write(b"RIFF" + b"\x01" * 512)
            and sb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=516, latency_ms=25.0)
        ),
        emit_event=lambda name, payload: events.append((name, payload)),
        work_dir=tmp_path,
    )
    sess._active_lang = "en-IN"
    sess._active_lang_hint = "en-IN"
    sess._active_device = "em-1"
    sess._single_shot_worker()

    acks = [p for n, p in events if n == "acknowledgement"]
    progress_acks = [a for a in acks if a.get("stage") == "progress"]
    completed_acks = [a for a in acks if a.get("stage") == "completed"]
    assert len(progress_acks) >= 1
    assert any("step" in (a.get("text") or "").lower() for a in progress_acks)
    assert len(completed_acks) == 1
    assert len(sess.audio.played) >= 2


def test_alarm_pm_with_tenglish_suffix_and_stop_unblocks_session(tmp_path):
    import subprocess
    import threading
    import time
    from types import SimpleNamespace
    import sarvam_bridge as sb
    from dhwani.adb_service import ADBService
    from dhwani.audio_capture import AudioManager, CaptureResult
    from dhwani.daily_workflows import parse_daily_life_intent
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline
    from dhwani.voice_session import VoiceSessionManager

    # 1. "Anna January 7th 7 PMki alarm set cheyava?" -> must be 19:00 (7:00 PM), never 7:00 AM!
    parsed = parse_daily_life_intent(
        "Anna January 7th 7 PMki alarm set cheyava?",
        "anna january 7th 7 pmki alarm set cheyava",
    )
    assert parsed is not None
    assert parsed["intent"] == "SET_ALARM"
    assert parsed["entities"]["hour"] == 19
    assert parsed["entities"]["minute"] == 0
    assert "january 7" in parsed["entities"]["requested_date"].lower()

    # 2. stop_session() unblocks start_session() immediately even if an older thread is unwinding
    gate = threading.Event()
    adb = ADBService(
        adb_bin="adb",
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device\n", ""),
    )
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )

    class BlockingAudio(AudioManager):
        def record_utterance(self, output_path, **kwargs):
            gate.wait(timeout=3.0)
            return CaptureResult(False, None, "cancelled", duration_s=0.1, speech_detected=False)

    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=BlockingAudio(),
        stt_fn=lambda *a, **kw: sb.STTResult(False, "empty_transcript"),
        tts_fn=lambda *a, **kw: sb.TTSResult(False, "error"),
        work_dir=tmp_path,
    )
    ok1, _ = sess.start_session(lang="en-IN", selected_device="em-1")
    assert ok1 is True
    sess.stop_session(cancel_active_task=True)
    assert sess.is_active() is False
    ok2, msg2 = sess.start_session(lang="en-IN", selected_device="em-1")
    assert ok2 is True, msg2
    gate.set()
    sess.stop_session(cancel_active_task=True)


def test_always_listening_rejects_ambient_speech_without_trigger_word(tmp_path):
    import subprocess
    import time
    from types import SimpleNamespace
    import sarvam_bridge as sb
    from dhwani.adb_service import ADBService
    from dhwani.audio_capture import AudioManager, CaptureResult, WakeCaptureResult
    from dhwani.memory import MemoryStore, PendingActionStore
    from dhwani.pipeline import DhwaniPipeline
    from dhwani.voice_session import VoiceSessionManager

    adb_cmds = []

    def _adb(cmd, **kw):
        joined = " ".join(cmd)
        adb_cmds.append(joined)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class FakeAudio(AudioManager):
        def __init__(self):
            super().__init__()
            self.cycle = 0

        def monitor_wake_word_or_command(self, spotter, command_output_path, **kwargs):
            self.cycle += 1
            with open(command_output_path, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 512)
            if self.cycle <= 2:
                if kwargs.get("on_mic_ready"):
                    kwargs["on_mic_ready"]()
                if kwargs.get("on_wake_detected"):
                    kwargs["on_wake_detected"]({"wake_word": "chinna", "confidence": 0.9, "latency_ms": 10.0})
                if kwargs.get("on_command_speech_start"):
                    kwargs["on_command_speech_start"]()
                cap = CaptureResult(True, command_output_path, "endpoint_detected", duration_s=0.9, speech_detected=True)
                return WakeCaptureResult(True, "B", wake_event={"wake_word": "chinna"}, capture=cap, reason="endpoint_detected")
            sess._wake_stop_event.set()
            return WakeCaptureResult(False, "stopped", reason="stopped_by_user")

        def play_wav(self, *a, **kw):
            return True, None

    transcripts = iter([
        "open settings right now",          # No trigger word -> MUST be ignored!
        "Hey Chinna, open settings",        # Trigger word present -> MUST execute!
    ])
    events = []
    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb),
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )
    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=FakeAudio(),
        stt_fn=lambda *a, **kw: sb.STTResult(True, "recognized", transcript=next(transcripts), language_code="en-IN", latency_ms=20.0),
        tts_fn=lambda text, output_path, **kw: (open(output_path, "wb").write(b"RIFF" + b"\x01" * 256) and sb.TTSResult(True, "synthesized", audio_path=output_path, language_code="en-IN", voice="priya", bytes_len=260, latency_ms=10.0)),
        emit_event=lambda name, payload: events.append((name, payload)),
        work_dir=tmp_path,
        wake_spotter=SimpleNamespace(reset=lambda: None),
    )
    ok, _ = sess.start_session(lang="en-IN", selected_device="em-1", wake_word_mode=True, wake_word="chinna")
    assert ok is True
    deadline = time.time() + 4.0
    while sess.is_active() and time.time() < deadline:
        time.sleep(0.05)

    assert any(n == "wake_filtered" and "open settings right now" in p.get("line", "") for n, p in events)
    assert sum(1 for n, p in events if n == "command_result") == 1
    assert any("android.settings.SETTINGS" in c for c in adb_cmds)
