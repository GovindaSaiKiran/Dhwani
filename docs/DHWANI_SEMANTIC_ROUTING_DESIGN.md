# DHWANI — Semantic Routing & Intent Disambiguation Design

---

## 1. Central Understanding Layer ([`dhwani/semantic_understanding.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/semantic_understanding.py))

Every utterance passes through [`understand_request`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/semantic_understanding.py#L228) producing a validated [`RequestUnderstanding`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/semantic_understanding.py#L17):
- `user_goal`, `domain`, `operation`, `target_application`, `target_package`
- Typed `entities` (e.g., `origin` / `destination` dicts preserving `spoken_name`, `resolved_name`, `station_code`)
- `sub_tasks` (ordered dependency sequence)
- `missing_information`, `requires_clarification`, `clarification_question`
- `ambiguity_candidates`, `requires_confirmation`, `risk_level`, `expected_outcome`

---

## 2. Installed-App Span Masking Before Domain Routing

[`extract_app_mentions`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/semantic_understanding.py#L130) dynamically consumes `AppInventoryService` records and masks longest matching installed app spans first (e.g. `"Where is my Train"` → `__APP_0__`) inside both [`dhwani/intent.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/intent.py) and [`parse_location_request`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py).
This guarantees internal app tokens such as `"where is"` or `"maps"` never hijack train tracking, app launch, or file search into Google Maps.

---

## 3. Disambiguation Matrix for Overloaded Words (`where`, `train`, `to`)

| Meaning Category | Example Input | Resolved Domain & Goal |
|---|---|---|
| Installed app launch | `"Where Is My Train open cheyyi."` | `apps` / `open_application` → `OPEN_APP` (`Where is my Train`) |
| Multi-step station search | `"Open Where Is My Train and search trains from Cherlapally, Telangana to Palakollu, Andhra Pradesh."` | `railway` / `search_trains` → `TRAVEL_ASSISTANCE` (`origin`, `destination`, `sub_tasks`) |
| Live train tracking | `"Train ekkada undho telusukovali."` | `railway` / `track_train_status` (`missing_information: ["train_number_or_name"]`) |
| Physical station directions | `"Railway station ki route chupinchu."` | `navigation` / `navigate_to_place` → `SEARCH_MAPS_NEARBY` (Google Maps) |
| Document discovery | `"Na certificate ekkada undo choodu."` | `files` / `find_document` → `FIND_AND_OPEN_FILE` |
