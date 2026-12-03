# DHWANI — Semantic NLU Evaluation Report

Evaluated across [`tests/test_semantic_nlu.py`](file:///c:/Users/Asus/Downloads/Artemis/tests/test_semantic_nlu.py) using diverse Telugu, English, Tenglish, multi-clause, ambiguous, corrective, and previously unseen paraphrases.

---

## 1. Per-Dimension Evaluation Summary

| Evaluation Dimension | Scope Tested | Observed Behaviour |
|---|---|---|
| **Goal Understanding** | Railway search, live train tracking, station navigation, app launch, file search/share, incomplete travel planning | Correctly isolates `search_trains`, `track_train_status`, `navigate_to_place`, `find_document`, `share_document`, `plan_travel` without `"where"`/`"train"` collisions. |
| **Intent Classification** | Multi-domain (`Where is my Train`, `YouTube`, `Maps`, `Files`) + unseen paraphrases | All test cases routed accurately (`TRAVEL_ASSISTANCE`, `OPEN_APP`, `YOUTUBE_CONTROL`, `FIND_AND_OPEN_FILE`, `SEARCH_MAPS_NEARBY`). |
| **Application Selection** | Dynamic inventory catalog matching | Selects `Where is my Train` / `ixigo Trains` for train search & tracking, `Maps` for physical station routes, `YouTube` for playback. |
| **Entity Extraction** | Preserving `"City, State"`, Telugu `nunchi` → `ki`, missing origin (`"Which train goes to Tirupati?"`) | Extracts full `origin`, `destination`, `train_number`, `file_query`, `query`. |
| **Context Retention & Corrections** | 4-turn travel funnel + `"Destination Palakollu kaadu, Vijayawada"` | Retains pending `destination`/`origin`/`mode` across turns; updates corrected destination in-place. |
| **Clarification Quality** | Missing train number, missing origin, missing file-share recipient, incomplete `"Naaku Palakollu vellali"` | Asks one concise Telugu question before executing. |
| **Safety Behaviour** | Travel payment/OTP screens, document share confirmation | Enforces confirmation on sharing & halts cleanly at payment/OTP screens. |

---

## 2. Known Partially Supported / Honest Boundaries
- Sentences requiring deep open-world reasoning when offline (`DHWANI_DISABLE_LLM=1`) fall back cleanly to clarification rather than guessing an app.
- Complex third-party app screen transitions without accessibility labels depend on optional screenshot fallback (`visual_ground_target`) and Gemini availability.
