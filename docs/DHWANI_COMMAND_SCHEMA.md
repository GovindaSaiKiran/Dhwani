# Dhwani — Command Intent Schema (`dhwani/intent.py`)

## Structured Intent Object (`CommandIntent`)

Every text command processed by Dhwani is converted into a validated, language-independent `CommandIntent`:

```json
{
  "request_id": "req-m4a9x-1b2c",
  "original_text": "వాట్సాప్ తెరువు",
  "detected_language": "te",
  "normalized_text": "open whatsapp",
  "intent": "OPEN_APP",
  "entities": {
    "app_key": "whatsapp",
    "app_name": "WhatsApp"
  },
  "confidence": 0.95,
  "execution_route": "FAST_PATH",
  "requires_confirmation": false,
  "confirmation_prompt": null,
  "clarification_prompt": null,
  "language_details": {
    "primary_language": "te",
    "is_mixed": false,
    "mixture_label": "Telugu",
    "scripts": ["Telugu"],
    "confidence": 0.97,
    "uncertain": false
  }
}
```

## Validation Rules (`CommandIntent.validate()`)
- `request_id`: required non-empty string.
- `detected_language`: required non-empty string.
- `intent`: must belong to `SUPPORTED_INTENTS`.
- `execution_route`: must be one of `FAST_PATH`, `ARTEMIS`, `CLARIFY`, `UNSUPPORTED`.
- `confidence`: numeric value in `[0.0, 1.0]`.
- Entity constraints:
  - `OPEN_APP` / `CLOSE_APP`: `entities.app_key` must exist in `APP_REGISTRY`.
  - `SET_VOLUME`: `entities.level` must be an integer in `[0, 15]`.
  - `CALL_CONTACT`: `entities.target` required (`requires_confirmation = True`).
  - `SEND_WHATSAPP`: `entities.target` and `entities.message` required (`requires_confirmation = True`).
  - `SEARCH_YOUTUBE`, `SEARCH_AMAZON`, `SEARCH_FLIPKART`, `SEARCH_PLAY_STORE`: `entities.query` required.
  - `TYPE_TEXT`: `entities.text` required.
  - `COMPLEX_TASK`: `entities.goal` required; sets `requires_confirmation = True` if sensitive keywords appear.

## Supported Intents & Routes

| Intent | Route | ADB Action | Confirmation Required |
|---|---|---|---|
| `OPEN_APP` | `FAST_PATH` | `pm path` check + `monkey` / `am start` | No (Yes if missing & category fallback offered) |
| `CLOSE_APP` | `FAST_PATH` | `pm path` check + `am force-stop` | Yes |
| `GO_HOME` | `FAST_PATH` | `input keyevent 3` | No |
| `GO_BACK` | `FAST_PATH` | `input keyevent 4` | No |
| `OPEN_SETTINGS` | `FAST_PATH` | `am start -a android.settings.SETTINGS` | No |
| `TAKE_SCREENSHOT` | `FAST_PATH` | `screencap -p` + `ls -l` verification | No |
| `TURN_ON_FLASHLIGHT` / `TURN_OFF_FLASHLIGHT` | `FAST_PATH` | `cmd flash_light set-torch 1/0` | No |
| `INCREASE_VOLUME` / `DECREASE_VOLUME` / `SET_VOLUME` | `FAST_PATH` | `input keyevent 24/25` or `cmd media_session volume` | No |
| `GET_DEVICE_STATUS` | `FAST_PATH` | `dumpsys battery` + `getprop ro.product.model` | No |
| `CALL_CONTACT` | `FAST_PATH` | `am start -a android.intent.action.CALL` | Yes |
| `SEND_WHATSAPP` | `FAST_PATH` | `am start -a android.intent.action.VIEW` + `keyevent 66` | Yes |
| `SEARCH_YOUTUBE` / `SEARCH_AMAZON` / `SEARCH_FLIPKART` / `SEARCH_PLAY_STORE` | `FAST_PATH` | `am start` search intent / URL | No |
| `TYPE_TEXT` | `FAST_PATH` | `input text` (escaped) | No |
| `RECENT_APPS`, `OPEN_NOTIFICATIONS`, `QUICK_SETTINGS`, `MEDIA_MUTE`, `MEDIA_PLAY_PAUSE`, `SCROLL_UP`, `SCROLL_DOWN` | `FAST_PATH` | `input keyevent` / `cmd statusbar` / `input swipe` | No |
| `COMPLEX_TASK` | `ARTEMIS` | `artemis run "<goal>" -s <serial> --standalone` | Yes if sensitive goal |
| `CLARIFY` | `CLARIFY` | None (asks user to clarify) | N/A |
| `UNSUPPORTED` | `UNSUPPORTED` | None (blocked for safety) | N/A |
