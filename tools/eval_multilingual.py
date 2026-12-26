"""Comprehensive Pan-Indian Natural Language Evaluation & Latency Benchmark Tool.

Evaluates each of the 10 target languages + code-mixed variants separately for:
- Language identification accuracy
- Intent accuracy
- Entity extraction accuracy
- Fast-path vs Artemis/Clarify routing accuracy
- Per-language breakdown (never hiding weak languages behind a single average)

Usage:
    python tools/eval_multilingual.py
    python tools/eval_multilingual.py --bench-adb RZGL52YX8DD
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import statistics
import sys
import time

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dhwani.intent import extract_intent  # noqa: E402
from dhwani.language import detect_language, normalize_command  # noqa: E402


# (text, expected_lang, expected_intent, expected_entities_subset, expected_route, style_tag)
EVAL_DATASET: list[tuple[str, str, str, dict, str, str]] = [
    # --- Telugu (native + colloquial + polite + Tenglish + ASR typos) ---
    ("వాట్సాప్ తెరువు", "te", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("వాట్సాప్ ఓపెన్ చేయగలవా", "te", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial_polite"),
    ("దయచేసి యూట్యూబ్ ఓపెన్ చెయ్యి", "te", "OPEN_APP", {"app_name": "YouTube"}, "FAST_PATH", "polite"),
    ("సెట్టింగ్స్ కి వెళ్ళు", "te", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "colloquial"),
    ("హోమ్ స్క్రీన్ కి వెళ్ళండి", "te", "GO_HOME", {}, "FAST_PATH", "polite"),
    ("వెనక్కి వెళ్ళు", "te", "GO_BACK", {}, "FAST_PATH", "native"),
    ("ఫ్లాష్లైట్ వెలిగించండి", "te", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native_polite"),
    ("టార్చ్ ఆఫ్ చేయి", "te", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("వాల్యూమ్ కొంచెం పెంచు", "te", "INCREASE_VOLUME", {}, "FAST_PATH", "colloquial"),
    ("వాల్యూమ్ తగ్గించు", "te", "DECREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("స్క్రీన్‌షాట్ తీయండి", "te", "TAKE_SCREENSHOT", {}, "FAST_PATH", "polite"),
    ("బ్యాటరీ ఎంత ఉందో చూడు", "te", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),
    ("WhatsApp open cheyyi", "te", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "tenglish"),
    ("battery entha undi cheppu", "te", "GET_DEVICE_STATUS", {}, "FAST_PATH", "tenglish"),
    ("torch light on cheyi", "te", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "tenglish"),
    ("home ki vellu", "te", "GO_HOME", {}, "FAST_PATH", "tenglish"),
    ("back vellu please", "te", "GO_BACK", {}, "FAST_PATH", "tenglish"),

    # --- Hindi (native + colloquial + Hinglish + ASR typos) ---
    ("व्हाट्सऐप खोलो", "hi", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("जरा व्हाट्सऐप खोल दो", "hi", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial"),
    ("सेटिंग्स खोलिए", "hi", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "polite"),
    ("होम पर जाओ", "hi", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("पीछे जाओ", "hi", "GO_BACK", {}, "FAST_PATH", "native"),
    ("फ्लैशलाइट जला दो", "hi", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "colloquial"),
    ("टॉर्च बंद कर दो", "hi", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "colloquial"),
    ("आवाज़ थोड़ी बढ़ा दो", "hi", "INCREASE_VOLUME", {}, "FAST_PATH", "colloquial"),
    ("वॉल्यूम कम कर दो", "hi", "DECREASE_VOLUME", {}, "FAST_PATH", "colloquial"),
    ("स्क्रीनशॉट ले लो", "hi", "TAKE_SCREENSHOT", {}, "FAST_PATH", "colloquial"),
    ("बैटरी कितनी है बताओ", "hi", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),
    ("WhatsApp kholo bhai", "hi", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "hinglish"),
    ("torch jalao", "hi", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "hinglish"),
    ("flashlight band karo", "hi", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "hinglish"),
    ("battery kitni hai", "hi", "GET_DEVICE_STATUS", {}, "FAST_PATH", "hinglish"),
    ("volume badhao please", "hi", "INCREASE_VOLUME", {}, "FAST_PATH", "hinglish"),
    ("home jao", "hi", "GO_HOME", {}, "FAST_PATH", "hinglish"),

    # --- Tamil (native + colloquial + Tanglish + ASR phonetic) ---
    ("வாட்ஸ்அப்பை திற", "ta", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("செட்டிங்ஸ் தெர", "ta", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "asr_phonetic"),
    ("வாட்ஸ்அப் ஓபன் பண்ணுங்க", "ta", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial_polite"),
    ("செட்டிங்ஸ் திறங்க", "ta", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "polite"),
    ("ஹோம் போ", "ta", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("பின்னால் போ", "ta", "GO_BACK", {}, "FAST_PATH", "native"),
    ("டார்ச் ஆன் பண்ணு", "ta", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("டார்ச் ஆஃப் பண்ணுங்க", "ta", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "polite"),
    ("வால்யூம் கூட்டு", "ta", "INCREASE_VOLUME", {}, "FAST_PATH", "colloquial"),
    ("சத்தம் குறை", "ta", "DECREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("ஸ்கிரீன்ஷாட் எடு", "ta", "TAKE_SCREENSHOT", {}, "FAST_PATH", "native"),
    ("பேட்டரி எவ்வளவு இருக்கு", "ta", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),
    ("WhatsApp open pannu", "ta", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "tanglish"),
    ("torch off pannu", "ta", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "tanglish"),
    ("battery check pannu", "ta", "GET_DEVICE_STATUS", {}, "FAST_PATH", "tanglish"),

    # --- Kannada (native + colloquial + Kanglish) ---
    ("ವಾಟ್ಸಾಪ್ ತೆರೆಯಿರಿ", "kn", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("ವಾಟ್ಸಾಪ್ ಓಪನ್ ಮಾಡಿ", "kn", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial"),
    ("ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆ", "kn", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "native"),
    ("ಹೋಮ್ ಗೆ ಹೋಗು", "kn", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("ಹಿಂದಕ್ಕೆ ಹೋಗು", "kn", "GO_BACK", {}, "FAST_PATH", "native"),
    ("ಟಾರ್ಚ್ ಆನ್ ಮಾಡು", "kn", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("ಟಾರ್ಚ್ ಆಫ್ ಮಾಡಿ", "kn", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "polite"),
    ("ವಾಲ್ಯೂಮ್ ಜಾಸ್ತಿ ಮಾಡು", "kn", "INCREASE_VOLUME", {}, "FAST_PATH", "colloquial"),
    ("ವಾಲ್ಯೂಮ್ ಕಡಿಮೆ ಮಾಡು", "kn", "DECREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("ಸ್ಕ್ರೀನ್‌ಶಾಟ್ ತೆಗೆ", "kn", "TAKE_SCREENSHOT", {}, "FAST_PATH", "native"),
    ("ಬ್ಯಾಟರಿ ಎಷ್ಟಿದೆ ನೋಡು", "kn", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),
    ("WhatsApp open madu", "kn", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "kanglish"),

    # --- Malayalam (native + colloquial + Manglish) ---
    ("വാട്ട്സ്ആപ്പ് തുറക്കൂ", "ml", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("വാട്സ്ആപ്പ് ഓപ്പൺ ആക്കൂ", "ml", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial"),
    ("സെറ്റിംഗ്സ് തുറക്കൂ", "ml", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "native"),
    ("ഹോമിൽ പോകൂ", "ml", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("പിന്നിലേക്ക് പോകൂ", "ml", "GO_BACK", {}, "FAST_PATH", "native"),
    ("ടോർച്ച് ഓൺ ആക്കൂ", "ml", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("ടോർച്ച് ഓഫ് ആക്കൂ", "ml", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("ശബ്ദം കൂട്ടൂ", "ml", "INCREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("വോളിയം കുറയ്ക്കൂ", "ml", "DECREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("സ്ക്രീൻഷോട്ട് എടുക്കൂ", "ml", "TAKE_SCREENSHOT", {}, "FAST_PATH", "native"),
    ("ബാറ്ററി എത്രയുണ്ട്", "ml", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),
    ("WhatsApp thurakku", "ml", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "manglish"),

    # --- Bengali (native + colloquial + Banglish) ---
    ("হোয়াটসঅ্যাপ খোলো", "bn", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("হোয়াটসঅ্যাপ ওপেন করুন", "bn", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "polite"),
    ("সেটিংস খোলো", "bn", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "native"),
    ("হোমে যাও", "bn", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("পিছনে যাও", "bn", "GO_BACK", {}, "FAST_PATH", "native"),
    ("টর্চ অন করো", "bn", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("ফ্ল্যাশলাইট বন্ধ করো", "bn", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "colloquial"),
    ("ভলিউম বাড়াও", "bn", "INCREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("আওয়াজ কমাও", "bn", "DECREASE_VOLUME", {}, "FAST_PATH", "colloquial"),
    ("স্ক্রিনশট নাও", "bn", "TAKE_SCREENSHOT", {}, "FAST_PATH", "native"),
    ("ব্যাটারি কত আছে দেখাও", "bn", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),
    ("WhatsApp khulo", "bn", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "banglish"),

    # --- Marathi (native + colloquial + Minglish) ---
    ("व्हॉट्सअॅप उघडा", "mr", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("व्हॉट्सॲप सुरू करा", "mr", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial"),
    ("सेटिंग्ज उघडा", "mr", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "native"),
    ("होमवर जा", "mr", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("मागे जा", "mr", "GO_BACK", {}, "FAST_PATH", "native"),
    ("टॉर्च चालू करा", "mr", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("फ्लॅशलाइट बंद करा", "mr", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("आवाज वाढवा", "mr", "INCREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("व्हॉल्यूम कमी करा", "mr", "DECREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("स्क्रीनशॉट घ्या", "mr", "TAKE_SCREENSHOT", {}, "FAST_PATH", "native"),
    ("बॅटरी किती आहे", "mr", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),
    ("WhatsApp ughada", "mr", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "minglish"),

    # --- Gujarati (native + colloquial + Gujlish) ---
    ("વોટ્સએપ ખોલો", "gu", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("વોટ્સએપ ઓપન કરો", "gu", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial"),
    ("સેટિંગ્સ ખોલો", "gu", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "native"),
    ("હોમ પર જાઓ", "gu", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("પાછા જાઓ", "gu", "GO_BACK", {}, "FAST_PATH", "native"),
    ("ટૉર્ચ ચાલુ કરો", "gu", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("ફ્લેશલાઇટ બંધ કરો", "gu", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("અવાજ વધારો", "gu", "INCREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("વોલ્યુમ ઘટાડો", "gu", "DECREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("સ્ક્રીનશોટ લો", "gu", "TAKE_SCREENSHOT", {}, "FAST_PATH", "native"),
    ("બેટરી કેટલી છે", "gu", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),

    # --- Punjabi (native + colloquial) ---
    ("ਵਟਸਐਪ ਖੋਲ੍ਹੋ", "pa", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "native"),
    ("ਸੈਟਿੰਗਸ ਖੋਲ੍ਹੋ", "pa", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "asr_phonetic"),
    ("ਵੱਟਸਐਪ ਓਪਨ ਕਰੋ", "pa", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "colloquial"),
    ("ਸੈਟਿੰਗਜ਼ ਖੋਲ੍ਹੋ", "pa", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "native"),
    ("ਹੋਮ ਤੇ ਜਾਓ", "pa", "GO_HOME", {}, "FAST_PATH", "colloquial"),
    ("ਪਿੱਛੇ ਜਾਓ", "pa", "GO_BACK", {}, "FAST_PATH", "native"),
    ("ਟਾਰਚ ਚਾਲੂ ਕਰੋ", "pa", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("ਫਲੈਸ਼ਲਾਈਟ ਬੰਦ ਕਰੋ", "pa", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "native"),
    ("ਆਵਾਜ਼ ਵਧਾਓ", "pa", "INCREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("ਵਾਲੀਅਮ ਘਟਾਓ", "pa", "DECREASE_VOLUME", {}, "FAST_PATH", "native"),
    ("ਸਕ੍ਰੀਨਸ਼ਾਟ ਲਓ", "pa", "TAKE_SCREENSHOT", {}, "FAST_PATH", "native"),
    ("ਬੈਟਰੀ ਕਿੰਨੀ ਹੈ", "pa", "GET_DEVICE_STATUS", {}, "FAST_PATH", "colloquial"),

    # --- English (natural + polite + ASR typos) ---
    ("Open WhatsApp", "en", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "standard"),
    ("Open WhatsApp please", "en", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "polite"),
    ("Could you open settings please", "en", "OPEN_SETTINGS", {"app_name": "Settings"}, "FAST_PATH", "polite"),
    ("Go home please", "en", "GO_HOME", {}, "FAST_PATH", "polite"),
    ("Go back", "en", "GO_BACK", {}, "FAST_PATH", "standard"),
    ("Turn flashlight on", "en", "TURN_ON_FLASHLIGHT", {}, "FAST_PATH", "word_order"),
    ("Turn flashlight off", "en", "TURN_OFF_FLASHLIGHT", {}, "FAST_PATH", "word_order"),
    ("Increase volume", "en", "INCREASE_VOLUME", {}, "FAST_PATH", "standard"),
    ("Take screenshot please", "en", "TAKE_SCREENSHOT", {}, "FAST_PATH", "polite"),
    ("Check battery status", "en", "GET_DEVICE_STATUS", {}, "FAST_PATH", "standard"),
    ("Open watsap", "en", "OPEN_APP", {"app_name": "WhatsApp"}, "FAST_PATH", "asr_typo"),

    # --- Clarification / Edge Cases / Complex Tasks ---
    ("హలో ఎలా ఉన్నావు", "te", "CLARIFY", {}, "CLARIFY", "ambiguous_native"),
    ("कुछ भी कर दो यार", "hi", "CLARIFY", {}, "CLARIFY", "ambiguous_native"),
    ("open quantumxyz", "en", "CLARIFY", {}, "CLARIFY", "unknown_app"),
    ("Open gallery and select the first photo", "en", "COMPLEX_TASK", {}, "ARTEMIS", "complex_task"),
]


def evaluate_nlp() -> dict:
    per_lang = defaultdict(lambda: {"total": 0, "lang_ok": 0, "intent_ok": 0, "entity_ok": 0, "route_ok": 0, "failures": []})
    all_lat_ms: list[float] = []

    for idx, (text, exp_lang, exp_intent, exp_ents, exp_route, style) in enumerate(EVAL_DATASET, 1):
        t0 = time.perf_counter()
        det = detect_language(text)
        norm = normalize_command(text, detection=det)
        intent_obj = extract_intent(f"eval-{idx}", det, norm)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        all_lat_ms.append(dt_ms)

        bucket = per_lang[exp_lang]
        bucket["total"] += 1
        lang_ok = det.primary_language == exp_lang
        intent_ok = intent_obj.intent == exp_intent
        entity_ok = all(intent_obj.entities.get(k) == v for k, v in exp_ents.items())
        route_ok = intent_obj.execution_route == exp_route

        if lang_ok:
            bucket["lang_ok"] += 1
        if intent_ok:
            bucket["intent_ok"] += 1
        if entity_ok:
            bucket["entity_ok"] += 1
        if route_ok:
            bucket["route_ok"] += 1

        if not (lang_ok and intent_ok and entity_ok and route_ok):
            bucket["failures"].append({
                "text": text,
                "style": style,
                "got_lang": det.primary_language,
                "norm": norm.normalized_text,
                "got_intent": intent_obj.intent,
                "got_entities": intent_obj.entities,
                "got_route": intent_obj.execution_route,
                "expected": f"{exp_lang} | {exp_intent} | {exp_ents} | {exp_route}",
            })

    summary = {
        "total_cases": len(EVAL_DATASET),
        "nlp_latency_p50_ms": round(statistics.median(all_lat_ms), 3),
        "nlp_latency_max_ms": round(max(all_lat_ms), 3),
        "per_language": dict(per_lang),
    }
    return summary


def benchmark_adb(serial: str) -> None:
    from dhwani.pipeline import DhwaniPipeline

    cmds = [
        ("Open WhatsApp", "en-IN"),
        ("Open settings", "en-IN"),
        ("Go home", "en-IN"),
        ("Turn on flashlight", "en-IN"),
        ("Turn off flashlight", "en-IN"),
        ("Increase volume", "en-IN"),
        ("Take screenshot", "en-IN"),
        ("Get device status", "en-IN"),
    ]
    pipe = DhwaniPipeline()
    totals: list[float] = []
    print(f"\n=== REAL ADB BENCHMARK ON {serial} ===")
    for cmd, hint in cmds:
        res = pipe.process_command(cmd, selected_device=serial, language_hint=hint)
        t_ms = float(res["timings_ms"].get("total", 0.0))
        totals.append(t_ms)
        print(f"  [{res['status']}] '{cmd}' -> {t_ms:.1f}ms (stages={res['timings_ms']})")
    s = sorted(totals)
    p50 = statistics.median(s)
    p95 = s[min(len(s) - 1, int(0.95 * (len(s) - 1)))]
    print(f"  P50={p50:.1f}ms | P95={p95:.1f}ms | MAX={max(s):.1f}ms")


def benchmark_voice_10langs(serial: str) -> None:
    import os
    import shutil
    import tempfile
    import soundfile as sf
    from sarvam_bridge import synthesize_speech_detailed
    from dhwani.audio_capture import AudioManager, CaptureResult
    from dhwani.pipeline import DhwaniPipeline
    from dhwani.voice_session import VoiceSessionManager

    cases = [
        ("en-IN", "Open settings"),
        ("te-IN", "సెట్టింగ్స్ తెరువు"),
        ("hi-IN", "सेटिंग्स खोलो"),
        ("ta-IN", "செட்டிங்ஸ் திற"),
        ("kn-IN", "ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆ"),
        ("ml-IN", "സെറ്റിംഗ്സ് തുറക്കൂ"),
        ("bn-IN", "সেটিংস খোলো"),
        ("mr-IN", "सेटिंग्ज उघडा"),
        ("gu-IN", "સેટિંગ્સ ખોલો"),
        ("pa-IN", "ਸੈਟਿੰਗਜ਼ ਖੋਲ੍ਹੋ"),
    ]

    class WavAudio(AudioManager):
        def __init__(self, wav):
            super().__init__()
            self.wav = wav
        def record_utterance(self, output_path, **kw):
            d, sr = sf.read(self.wav, dtype="int16")
            sf.write(output_path, d.reshape(-1), sr, subtype="PCM_16")
            t = time.monotonic()
            return CaptureResult(
                True, output_path, "endpoint_detected", duration_s=len(d) / float(sr),
                speech_detected=True, sample_rate=sr, frames=len(d), wav_bytes=os.path.getsize(output_path),
                timings_mono={"mic_initialized": t - 0.5, "first_audio_received": t - 0.4, "speech_detected": t - 0.3, "recording_ended": t, "audio_buffer_finalized": t + 0.002},
            )
        def play_wav(self, audio_path, **kw):
            return True, None

    pipe = DhwaniPipeline()
    sess = VoiceSessionManager(pipeline=pipe, audio_manager=WavAudio(""))
    tmp_dir = tempfile.mkdtemp(prefix="dhwani_10lang_")
    exec_done_ms: list[float] = []
    tts_done_ms: list[float] = []
    ok_cnt = 0

    print(f"\n=== 10-LANGUAGE LIVE VOICE E2E ON {serial} (Gnani STT + NLP + ADB + Gnani TTS) ===")
    try:
        for lang, phrase in cases:
            w = os.path.join(tmp_dir, f"{lang}.wav")
            synthesize_speech_detailed(phrase, output_path=w, lang=lang)
            sess.audio = WavAudio(w)
            sess.start_session(lang=lang, selected_device=serial, voice_responses_enabled=True)
            sess._worker_thread.join(timeout=30.0)
            st = sess.get_status()
            rep = st.get("last_latency_report") or {}
            durs = rep.get("durations_ms", {})
            rec = st.get("last_recognition_diag") or {}
            e_ms = durs.get("post_speech_to_exec_done_ms")
            t_ms = durs.get("post_speech_to_tts_done_ms")
            if e_ms is not None:
                exec_done_ms.append(e_ms)
            if t_ms is not None:
                tts_done_ms.append(t_ms)
            passed = (st["ui_status"] == "IDLE" and rec.get("intent") == "OPEN_SETTINGS")
            if passed:
                ok_cnt += 1
            print(
                f"  [{lang}] raw=\"{rec.get('raw_stt_transcript')}\" norm=\"{rec.get('normalized_transcript')}\" "
                f"intent={rec.get('intent')} stt={durs.get('stt_ms')}ms exec={durs.get('execution_ms')}ms "
                f"tts={durs.get('tts_synth_only_ms')}ms post_exec={e_ms}ms post_tts={t_ms}ms pass={passed}"
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if exec_done_ms:
        s1 = sorted(exec_done_ms)
        s2 = sorted(tts_done_ms)
        print(
            f"  10-LANG E2E: {ok_cnt}/{len(cases)} passed | "
            f"exec_done P50={statistics.median(s1):.1f}ms P95={s1[min(len(s1)-1, int(0.95*(len(s1)-1)))]:.1f}ms MAX={max(s1):.1f}ms | "
            f"full_tts P50={statistics.median(s2):.1f}ms P95={s2[min(len(s2)-1, int(0.95*(len(s2)-1)))]:.1f}ms MAX={max(s2):.1f}ms"
        )


def main():
    parser = argparse.ArgumentParser(description="Dhwani Multilingual NLP & Latency Evaluator")
    parser.add_argument("--bench-adb", type=str, default="", help="Optional ADB serial to benchmark fast-path commands live")
    parser.add_argument("--bench-voice", action="store_true", help="Run 10-language live Gnani STT/TTS + ADB benchmark")
    args = parser.parse_args()

    rep = evaluate_nlp()
    print(f"=== MULTILINGUAL EVAL ({rep['total_cases']} cases, NLP P50={rep['nlp_latency_p50_ms']}ms, Max={rep['nlp_latency_max_ms']}ms) ===")
    for lang, d in sorted(rep["per_language"].items()):
        t = d["total"]
        print(
            f"  {lang}: {d['intent_ok']}/{t} intent | {d['entity_ok']}/{t} entity | "
            f"{d['lang_ok']}/{t} lang | {d['route_ok']}/{t} route"
        )
        for f in d["failures"]:
            print(f"    FAIL [{f['style']}] '{f['text']}' -> lang={f['got_lang']} norm='{f['norm']}' got={f['got_intent']}/{f['got_route']} (exp: {f['expected']})")

    if args.bench_adb:
        benchmark_adb(args.bench_adb)
        if args.bench_voice:
            benchmark_voice_10langs(args.bench_adb)


if __name__ == "__main__":
    main()
