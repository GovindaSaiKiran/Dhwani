# DHWANI — Safety, Privacy & Permission Matrix

Generated from [`dhwani/capabilities.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/capabilities.py) (`/api/capabilities`).

| Capability | Risk Level | Explicit Confirmation Required? | Key Restrictions & Privacy Controls |
|---|---|---|---|
| `CALL_CONTACT` | MEDIUM | Yes | Multi-match contact disambiguation (`select_contact`) + final Yes/No check before dialing |
| `LOOKUP_CONTACT` | LOW | No | Masks phone tail in UI/voice summaries (`***1234`) |
| `ADD_CONTACT` | MEDIUM | Yes | Saves locally after approval and opens official Android Contacts editor |
| `CALL_HISTORY_REDIAL` | LOW | No | Confirmation required before dialing any entry |
| `SEND_WHATSAPP` | MEDIUM | Yes | Recipient + message readback before tapping Send; distinguishes `drafted` / `sent` / `delivered`; no raw chat logged |
| `READ_WHATSAPP_MESSAGES` | MEDIUM | Yes | Reads ONLY currently open visible chat screen; redacts OTP/PIN via `sanitize_conversation_text` |
| `SHARE_FILE_WHATSAPP` | MEDIUM | Yes | Confirms file & recipient before triggering `ACTION_SEND` `content://` share |
| `YOUTUBE_CONTROL` | LOW | No | Never claims `PLAYING` without `dumpsys media_session` confirmation |
| `FIND_AND_OPEN_FILE` | LOW | No | Scoped MediaStore access only; refuses password-encrypted PDFs without bypassing |
| `TRAVEL_ASSISTANCE` | HIGH | Yes | Never fabricates fares/PNR; stops automatically at OTP/CAPTCHA/UPI payment screens |
| `MAPS_NAVIGATION` | LOW / Confirm | Disambiguation + Confirm | Zero Maps APIs/keys; blocks nearby search when `location_mode == 0` |
| `APP_DISCOVERY_AND_PLAY_STORE` | MEDIUM | Yes (if installing) | Play Store official source only; no APK sideloading |
| `DEVICE_CONTROLS_AND_ALARMS` | LOW | No (UI confirm for Alarm/Wi-Fi) | Never silently toggles security, location, accessibility, or Wi-Fi credentials |
