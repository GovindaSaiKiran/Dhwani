# DHWANI — Natural Language Understanding & Routing Audit

Generated after empirically probing the existing NLU, conversational routing, intent extraction, multitask splitting, and application discovery pipeline on real utterances prior to modifying code.

---

## 1. Empirical Root Causes Observed

Probing [`extract_intent`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/intent.py), [`parse_location_request`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py), [`ConversationalEngine`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/conversation_engine.py), and [`build_multitask_plan`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/multitask.py) exposed 7 architectural flaws:

| Failure Example Observed | Actual Current Output | Root Cause |
|---|---|---|
| `"Open Where Is My Train and search trains from Cherlapally, Telangana to Palakollu, Andhra Pradesh."` | `SEARCH_MAPS_PLACE` (`destination_query: 'Open My Train and trains from Cherlapally, Telangana Palakollu, Andhra Pradesh'`) | `parse_location_request` matched `"where is"` inside the app title **before** app discovery or compound-task clause parsing. |
| `"Where Is My Train open cheyyi."` | `SEARCH_MAPS_PLACE` (`destination_query: 'My Train open cheyyi'`) | `"where is"` hijack ran before dynamic app-name matching (`AppInventoryService`). |
| `"Where Is My Train open chesi Cherlapally nunchi Palakollu ki trains choodu."` | `SEARCH_MAPS_PLACE` | Same `"where is"` hijack + missing Telugu sequential connector (`chesi`, `చేసి`) and Telugu origin/destination parsing (`nunchi` → `ki`). |
| `"Train ekkada undho telusukovali."` | `CLARIFY` | Ambiguous word overlap (`train` + `ekkada`) failed both Maps and daily-life rules when semantic live-train-status vs station-navigation disambiguation was missing. |
| `"Na certificate ekkada undo choodu."` | `CLARIFY` | File regex only checked hardcoded tokens (`pdf`, `docx`, `aadhaar`) rather than semantic document discovery (`certificate`, `hall ticket`, `marksheet`, etc.). |
| `"Naaku Palakollu vellali."` | `CLARIFY` | Incomplete travel goal did not trigger multi-turn structured slot collection (`mode` → `origin` → `destination`). |
| `"Destination Palakollu kaadu, Vijayawada."` | `CLARIFY` | No general mid-conversation entity-correction handler outside WhatsApp/Call. |

### Structural Bottlenecks in Existing Pipeline
1. **Keyword Precedence Over Whole-Sentence Semantics**: [`dhwani/intent.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/intent.py) runs regex rules sequentially (`5b Maps` → `5c Daily` → `6 Open App`), causing isolated tokens (`"where is"`, `"to"`) inside app names or train queries to misroute.
2. **Shallow Compound Clause Splitting**: [`split_multitask_clauses`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/multitask.py) splits on every `, ` (breaking `"Cherlapally, Telangana"`) and omits Telugu clause joiners (`chesi`, `చేసి`, `tarvatha`).
3. **App Discovery Bypassed for Multi-Step & Non-Launch Phrases**: `ConversationalEngine.reason()` only forwards `app_resolver` when `"open "` / `"close "` or `<= 3` tokens appear, missing installed app mentions in longer sentences.
4. **LLM Outputs Not Bound to Structured Capability Plans**: `ConversationalEngine._reason_with_llm()` outputs loose `action_command` strings without structured schema validation (`user_goal`, `domain`, `operation`, `target_application`, typed `entities`, `missing_information`, `ambiguity`, `expected_outcome`).
5. **Narrow Multi-Turn Context State**: `PendingTask` currently handles mainly WhatsApp/Call slots and Maps candidate lists; it does not retain arbitrary domain goals, origin/destination/mode slots, or entity corrections (`X kaadu, Y`).

---

## 2. Target Architecture Fix (Incremental, Preserving Completed Milestones)

1. Introduce **`dhwani/semantic_understanding.py`**:
   - Typed, validated **`RequestUnderstanding`** schema (`user_goal`, `domain`, `operation`, `target_application`, `target_package`, `entities`, `sub_tasks`, `missing_information`, `requires_clarification`, `clarification_question`, `requires_confirmation`, `confirmation_prompt`, `conversation_context_required`, `risk_level`, `expected_outcome`).
   - App-name masking / dynamic inventory matching **first** (so `"Where Is My Train"` is recognized as an installed app, never stripped as `"where is"`).
   - Holistic semantic analyzer (deterministic fast-path + structured context & LLM semantic fallback only when genuinely ambiguous/multi-intent/conversational).
   - Reference & correction resolver (`"Aa app open cheyyi"`, `"Ade search cheyyi"`, `"First option"`, `"Palakollu kaadu Vijayawada"`).
2. Enhance **`dhwani/multitask.py`** to stop breaking `"City, State"` commas, recognize `"chesi"`/`"చేసి"`, and decompose compound intents (`OPEN_APP` → domain action / `GenericUIEngine` goal).
3. Wire **`ConversationalEngine`**, **`intent.py`**, and **`pipeline.py`** to inspect `RequestUnderstanding` + `AppInventoryService` dynamically and run domain workflows (`Where Is My Train` / `ixigo` / `YouTube` / `Maps` / `Files` / `WhatsApp` / `Contacts`) via verified generic UI automation + existing fast paths.
