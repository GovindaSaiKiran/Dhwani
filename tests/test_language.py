"""Phase 2 Multilingual Language Detection & Normalization Tests."""

import pytest

from dhwani.intent import extract_intent
from dhwani.language import detect_language, normalize_command


MULTILINGUAL_OPEN_WHATSAPP_CASES = [
    ("te", "వాట్సాప్ తెరువు"),
    ("hi", "व्हाट्सऐप खोलो"),
    ("ta", "வாட்ஸ்அப்பை திற"),
    ("kn", "ವಾಟ್ಸಾಪ್ ತೆರೆಯಿರಿ"),
    ("ml", "വാട്ട്സ്ആപ്പ് തുറക്കൂ"),
    ("bn", "হোয়াটসঅ্যাপ খোলো"),
    ("mr", "व्हॉट्सअॅप उघडा"),
    ("gu", "વોટ્સએપ ખોલો"),
    ("pa", "ਵਟਸਐਪ ਖੋਲ੍ਹੋ"),
    ("en", "Open WhatsApp"),
    ("hi", "WhatsApp kholo"),
    ("te", "WhatsApp open cheyyi"),
    ("ta", "WhatsApp open pannu"),
]


@pytest.mark.parametrize("expected_lang,text", MULTILINGUAL_OPEN_WHATSAPP_CASES)
def test_multilingual_open_whatsapp_acceptance(expected_lang, text):
    det = detect_language(text)
    norm = normalize_command(text, detection=det)
    intent = extract_intent("test-wa", det, norm)

    assert det.primary_language == expected_lang
    assert norm.original_text == text
    assert intent.intent == "OPEN_APP"
    assert intent.entities["app_name"] == "WhatsApp"
    assert intent.execution_route == "FAST_PATH"


MULTILINGUAL_COMMANDS_DATASET = [
    # Telugu
    ("వాట్సాప్ తెరువు", "te", "OPEN_APP", "FAST_PATH"),
    ("ఫ్లాష్లైట్ ఆన్ చేయి", "te", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("ఫ్లాష్లైట్ ఆఫ్ చేయి", "te", "TURN_OFF_FLASHLIGHT", "FAST_PATH"),
    ("సెట్టింగ్స్ తెరువు", "te", "OPEN_SETTINGS", "FAST_PATH"),
    ("హోమ్ స్క్రీన్", "te", "GO_HOME", "FAST_PATH"),
    ("వాల్యూమ్ పెంచు", "te", "INCREASE_VOLUME", "FAST_PATH"),
    ("వాల్యూమ్ తగ్గించు", "te", "DECREASE_VOLUME", "FAST_PATH"),
    ("స్క్రీన్‌షాట్ తీయి", "te", "TAKE_SCREENSHOT", "FAST_PATH"),
    # Hindi
    ("व्हाट्सऐप खोलो", "hi", "OPEN_APP", "FAST_PATH"),
    ("सेटिंग्स खोलो", "hi", "OPEN_SETTINGS", "FAST_PATH"),
    ("टॉर्च चालू करो", "hi", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("टॉर्च बंद करो", "hi", "TURN_OFF_FLASHLIGHT", "FAST_PATH"),
    ("वॉल्यूम बढ़ाओ", "hi", "INCREASE_VOLUME", "FAST_PATH"),
    ("वॉल्यूम कम करो", "hi", "DECREASE_VOLUME", "FAST_PATH"),
    ("स्क्रीनशॉट लो", "hi", "TAKE_SCREENSHOT", "FAST_PATH"),
    ("यूट्यूब खोलो", "hi", "OPEN_APP", "FAST_PATH"),
    # Tamil
    ("வாட்ஸ்அப்பை திற", "ta", "OPEN_APP", "FAST_PATH"),
    ("செட்டிங்ஸ் திற", "ta", "OPEN_SETTINGS", "FAST_PATH"),
    ("டார்ச் ஆன் பண்ணு", "ta", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("ஸ்கிரீன்ஷாட் எடு", "ta", "TAKE_SCREENSHOT", "FAST_PATH"),
    # Kannada
    ("ವಾಟ್ಸಾಪ್ ತೆರೆಯಿರಿ", "kn", "OPEN_APP", "FAST_PATH"),
    ("ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆ", "kn", "OPEN_SETTINGS", "FAST_PATH"),
    ("ಟಾರ್ಚ್ ಆನ್ ಮಾಡು", "kn", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("ಸ್ಕ್ರೀನ್‌ಶಾಟ್ ತೆಗೆ", "kn", "TAKE_SCREENSHOT", "FAST_PATH"),
    # Malayalam
    ("വാട്ട്സ്ആപ്പ് തുറക്കൂ", "ml", "OPEN_APP", "FAST_PATH"),
    ("സെറ്റിംഗ്സ് തുറക്കൂ", "ml", "OPEN_SETTINGS", "FAST_PATH"),
    ("ടോർച്ച് ഓൺ ആക്കൂ", "ml", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("സ്ക്രീൻഷോട്ട് എടുക്കൂ", "ml", "TAKE_SCREENSHOT", "FAST_PATH"),
    # Bengali
    ("হোয়াটসঅ্যাপ খোলো", "bn", "OPEN_APP", "FAST_PATH"),
    ("সেটিংস খোলো", "bn", "OPEN_SETTINGS", "FAST_PATH"),
    ("টর্চ অন করো", "bn", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("স্ক্রিনশট নাও", "bn", "TAKE_SCREENSHOT", "FAST_PATH"),
    # Marathi
    ("व्हॉट्सअॅप उघडा", "mr", "OPEN_APP", "FAST_PATH"),
    ("सेटिंग्ज उघडा", "mr", "OPEN_SETTINGS", "FAST_PATH"),
    ("टॉर्च चालू करा", "mr", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("स्क्रीनशॉट घ्या", "mr", "TAKE_SCREENSHOT", "FAST_PATH"),
    # Gujarati
    ("વોટ્સએપ ખોલો", "gu", "OPEN_APP", "FAST_PATH"),
    ("સેટિંગ્સ ખોલો", "gu", "OPEN_SETTINGS", "FAST_PATH"),
    ("ટૉર્ચ ચાલુ કરો", "gu", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("સ્ક્રીનશોટ લો", "gu", "TAKE_SCREENSHOT", "FAST_PATH"),
    # Punjabi
    ("ਵਟਸਐਪ ਖੋਲ੍ਹੋ", "pa", "OPEN_APP", "FAST_PATH"),
    ("ਸੈਟਿੰਗਜ਼ ਖੋਲ੍ਹੋ", "pa", "OPEN_SETTINGS", "FAST_PATH"),
    ("ਟਾਰਚ ਚਾਲੂ ਕਰੋ", "pa", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("ਸਕ੍ਰੀਨਸ਼ਾਟ ਲਓ", "pa", "TAKE_SCREENSHOT", "FAST_PATH"),
    # English & Mixed
    ("Open WhatsApp", "en", "OPEN_APP", "FAST_PATH"),
    ("Go to home screen", "en", "GO_HOME", "FAST_PATH"),
    ("Go back", "en", "GO_BACK", "FAST_PATH"),
    ("Open settings", "en", "OPEN_SETTINGS", "FAST_PATH"),
    ("Turn on flashlight", "en", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("Turn off torchlight", "en", "TURN_OFF_FLASHLIGHT", "FAST_PATH"),
    ("Increase volume", "en", "INCREASE_VOLUME", "FAST_PATH"),
    ("Decrease volume", "en", "DECREASE_VOLUME", "FAST_PATH"),
    ("Set volume to 8", "en", "SET_VOLUME", "FAST_PATH"),
    ("Take a screenshot", "en", "TAKE_SCREENSHOT", "FAST_PATH"),
    ("Check battery status", "en", "GET_DEVICE_STATUS", "FAST_PATH"),
    ("WhatsApp kholo", "hi", "OPEN_APP", "FAST_PATH"),
    ("Settings on karo", "hi", "OPEN_SETTINGS", "FAST_PATH"),
    ("WhatsApp open cheyyi", "te", "OPEN_APP", "FAST_PATH"),
    ("Torch on cheyyi", "te", "TURN_ON_FLASHLIGHT", "FAST_PATH"),
    ("YouTube open pannu", "ta", "OPEN_APP", "FAST_PATH"),
]


@pytest.mark.parametrize("text,expected_lang,expected_intent,expected_route", MULTILINGUAL_COMMANDS_DATASET)
def test_multilingual_dataset_accuracy(text, expected_lang, expected_intent, expected_route):
    det = detect_language(text)
    norm = normalize_command(text, detection=det)
    intent = extract_intent("ds-1", det, norm)

    assert det.primary_language == expected_lang
    assert intent.intent == expected_intent
    assert intent.execution_route == expected_route


def test_mixed_language_detection_labels():
    hinglish = detect_language("WhatsApp kholo")
    tenglish = detect_language("WhatsApp open cheyyi")
    tanglish = detect_language("YouTube open pannu")
    script_mix = detect_language("వాట్సాప్ open")

    assert hinglish.is_mixed and "Hinglish" in hinglish.mixture_label
    assert tenglish.is_mixed and "Tenglish" in tenglish.mixture_label
    assert tanglish.is_mixed and "Tanglish" in tanglish.mixture_label
    assert script_mix.is_mixed and script_mix.primary_language == "te"


def test_unicode_zero_width_and_punctuation_handling():
    noisy = "  \ufeffవాట్సాప్\u200c తెరువు!!!  "
    det = detect_language(noisy)
    norm = normalize_command(noisy, det)
    intent = extract_intent("u-1", det, norm)

    assert norm.original_text == noisy
    assert intent.intent == "OPEN_APP"
    assert intent.entities["app_name"] == "WhatsApp"


def test_no_unsafe_over_normalization_of_unknown_or_message_content():
    msg_cmd = "send whatsapp to Rahul saying I will reach in 10 minutes at 9876543210"
    det = detect_language(msg_cmd)
    norm = normalize_command(msg_cmd, det)
    intent = extract_intent("m-1", det, norm)

    assert intent.intent == "SEND_WHATSAPP"
    assert intent.entities["target"] == "Rahul"
    assert "9876543210" in intent.entities["message"]
    assert "10 minutes" in intent.entities["message"]

    gibberish = normalize_command("xzqwk")
    g_intent = extract_intent("g-1", detect_language("xzqwk"), gibberish)
    assert g_intent.intent == "CLARIFY"
    assert g_intent.execution_route == "CLARIFY"


@pytest.mark.parametrize("text,expected_lang,expected_intent", [
    ("Open WhatsApp please", "en", "OPEN_APP"),
    ("Turn flashlight on", "en", "TURN_ON_FLASHLIGHT"),
    ("Turn flashlight off", "en", "TURN_OFF_FLASHLIGHT"),
    ("WhatsApp kholo bhai", "hi", "OPEN_APP"),
    ("जरा व्हाट्सऐप खोल दो", "hi", "OPEN_APP"),
    ("వాట్సాప్ ఓపెన్ చేయగలవా", "te", "OPEN_APP"),
    ("home ki vellu", "te", "GO_HOME"),
    ("செட்டிங்ஸ் தெர", "ta", "OPEN_SETTINGS"),
    ("ਸੈਟਿੰਗਸ ਖੋਲ੍ਹੋ", "pa", "OPEN_SETTINGS"),
    ("ஹோம் போ", "ta", "GO_HOME"),
    ("ಹೋಮ್ ಗೆ ಹೋಗು", "kn", "GO_HOME"),
    ("ഹോമിൽ പോകൂ", "ml", "GO_HOME"),
    ("হোমে যাও", "bn", "GO_HOME"),
    ("होमवर जा", "mr", "GO_HOME"),
    ("હોમ પર જાઓ", "gu", "GO_HOME"),
    ("PhonePe open chey.", "te", "OPEN_APP"),
    ("Big B ni open che.", "te", "OPEN_APP"),
    ("chess open che.", "te", "OPEN_APP"),
])
def test_colloquial_polite_asr_and_mixed_commands_fast_path(text, expected_lang, expected_intent):
    det = detect_language(text)
    norm = normalize_command(text, detection=det)
    intent = extract_intent("colloq-1", det, norm)

    assert det.primary_language == expected_lang
    assert intent.intent == expected_intent
    assert intent.execution_route == "FAST_PATH"


def test_ambiguous_native_phrases_clarify_in_native_language_not_artemis():
    for text, exp_lang in [("హలో ఎలా ఉన్నావు", "te"), ("कुछ भी कर दो यार", "hi")]:
        det = detect_language(text)
        norm = normalize_command(text, detection=det)
        intent = extract_intent("amb-1", det, norm)
        assert intent.intent == "CLARIFY"
        assert intent.execution_route == "CLARIFY"
        assert intent.clarification_prompt and any(ord(c) > 127 for c in intent.clarification_prompt)
